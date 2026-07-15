"""盘中持仓监控：实时行情、日内回撤、风控与目标偏离。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, time as dtime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from quant.common.config import load_ops_config, resolve_repo_path
from quant.data import is_trading_day
from quant.data.codes import normalize_stock_code
from quant.features.data_ingestion import build_realtime_for_monitor
from quant.features.paper_trading import load_state, save_state
from quant.paper.portfolio import ensure_today_open_nav
from quant.features.risk_control import load_risk_limits_dict
from quant.ops.alerts import (
    build_monitor_webhook_body,
    get_webhook_url,
    send_webhook_detail,
)
from quant.ops.risk_checks import check_risk


def is_trading_hour(now: datetime) -> bool:
    t = now.time()
    morning = dtime(9, 30) <= t <= dtime(11, 30)
    afternoon = dtime(13, 0) <= t <= dtime(15, 0)
    return morning or afternoon


def _session_should_stop(now: datetime, session_end: str) -> bool:
    try:
        h, m = map(int, session_end.split(":"))
        return now.time() >= dtime(h, m)
    except ValueError:
        return now.time() >= dtime(15, 5)


def _resolve_stop_file(ops: dict) -> Path:
    mon = ops.get("monitor", {})
    paths = ops.get("paths", {})
    rel = mon.get(
        "stop_file",
        str(Path(paths.get("monitor_reports", "final work/reports/monitor")) / "STOP"),
    )
    return resolve_repo_path(rel)


def _stop_requested(stop_path: Path) -> bool:
    return stop_path.exists()


def request_monitor_stop(*, stop_file: str | Path | None = None, ops: dict | None = None) -> Path:
    """通知正在运行的 loop 监控优雅退出（写入停止标记文件）。"""
    ops = ops if ops is not None else load_ops_config()
    stop_path = resolve_repo_path(stop_file) if stop_file else _resolve_stop_file(ops)
    stop_path.parent.mkdir(parents=True, exist_ok=True)
    stop_path.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    print(f"[盘中监控] 已请求停止 → {stop_path}")
    print("    正在运行的 monitor --loop 将在本轮结束后退出（最长约一个轮询间隔）")
    return stop_path


def _clear_stop_file(stop_path: Path) -> None:
    if stop_path.exists():
        stop_path.unlink()


def _sleep_until_stop(seconds: float, stop_path: Path) -> bool:
    """分段 sleep，便于响应停止文件。返回 True 表示收到停止请求。"""
    if seconds <= 0:
        return _stop_requested(stop_path)
    deadline = time.time() + seconds
    while time.time() < deadline:
        if _stop_requested(stop_path):
            return True
        time.sleep(min(1.0, deadline - time.time()))
    return False


def _save_snapshot(monitor_dir: Path, payload: dict) -> Path:
    monitor_dir.mkdir(parents=True, exist_ok=True)
    fname = datetime.now().strftime("%H%M%S") + ".json"
    path = monitor_dir / fname
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, default=str)
    return path


def _run_monitor_round(
    *,
    now: datetime,
    state_path: Path,
    tgt_path: Path,
    monitor_dir: Path,
    ops: dict,
    mon: dict,
    risk: dict,
    webhook: str | None,
    fmt: str,
    force: bool = False,
) -> None:
    state = load_state(state_path)
    target_weights = None
    if tgt_path.exists():
        target_weights = pd.read_csv(tgt_path)
        target_weights["code"] = (
            target_weights["code"].astype(str).map(normalize_stock_code)
        )

    if not force and not is_trading_hour(now):
        print(f"[{now}] 非连续竞价时段（等待中）")
        return
    if not state.holdings:
        print(f"[{now}] 无持仓，跳过风控计算")
        return

    manager = build_realtime_for_monitor(ops=ops)
    codes = list(state.holdings.keys())
    quotes_list = manager.get_quotes(codes)
    quotes = {q.code: q for q in quotes_list}

    today = now.strftime("%Y-%m-%d")
    state, open_locked = ensure_today_open_nav(state, today, quotes=quotes)
    if open_locked:
        save_state(state_path, state)
        print(f"[{now}] 锁定开盘基准 NAV={state.open_nav:.4f}（{today}）")

    status = check_risk(
        state,
        quotes,
        target_weights,
        max_drawdown=float(mon.get("max_intraday_drawdown", 0.03)),
        max_single=float(risk.get("max_single_weight", 0.05)),
        max_industry=float(risk.get("max_industry_weight", 0.25)),
        weight_drift_threshold=float(mon.get("weight_drift_threshold", 0.02)),
        quote_stale_seconds=float(mon.get("quote_stale_seconds", 120)),
    )
    status["timestamp"] = now.isoformat(timespec="seconds")
    snap_path = _save_snapshot(monitor_dir, status)
    print(
        f"[{now}] NAV≈{status['nav']:.4f} "
        f"回撤={status['intraday_drawdown']:.2%} "
        f"alerts={len(status['alerts'])} → {snap_path.name}"
    )
    if not status["alerts"]:
        return

    print(f"!! 告警 {len(status['alerts'])} 条 !!")
    for line in status["alerts"]:
        print(f"  · {line}")

    if not webhook:
        return
    wh = send_webhook_detail(
        webhook,
        "量化盘中告警",
        build_monitor_webhook_body(
            alerts=status["alerts"],
            nav=float(status["nav"]),
            intraday_drawdown=float(status["intraday_drawdown"]),
            timestamp=status["timestamp"],
        ),
        fmt=fmt,
    )
    if not wh["ok"]:
        print(
            f"  Webhook 失败 errcode={wh.get('errcode')} errmsg={wh.get('errmsg')}"
        )


def main(
    loop: bool = False,
    interval_sec: int | None = None,
    *,
    stop_file: str | None = None,
    force: bool = False,
) -> int:
    ops = load_ops_config()
    mon = ops.get("monitor", {})
    alerts_cfg = ops.get("alerts", {})
    paths = ops.get("paths", {})
    interval = interval_sec or int(mon.get("interval_sec", 60))
    session_end = str(mon.get("session_end", "15:05"))
    stop_path = resolve_repo_path(stop_file) if stop_file else _resolve_stop_file(ops)

    if not force and ops.get("schedule", {}).get("skip_non_trading_days", True):
        if not is_trading_day(datetime.now().date()):
            print("[盘中监控] 非交易日，退出")
            return 0

    if force:
        print("[盘中监控] 测试模式 (--force)：忽略交易时段/收盘限制")

    state_path = resolve_repo_path(
        paths.get("paper_state", "final work/reports/paper/portfolio_state.json")
    )
    day = datetime.now().strftime("%Y-%m-%d")
    daily_dir = resolve_repo_path(paths.get("daily_reports", "final work/reports/daily")) / day
    tgt_path = daily_dir / "target_weights.csv"
    monitor_dir = resolve_repo_path(paths.get("monitor_reports", "final work/reports/monitor")) / day

    risk = load_risk_limits_dict()
    webhook = get_webhook_url(alerts_cfg.get("webhook_url_env", "ALERT_WEBHOOK_URL"))
    fmt = alerts_cfg.get("webhook_format", "generic")

    if loop:
        _clear_stop_file(stop_path)
        print(f"[盘中监控] 启动 loop={loop} interval={interval}s")
        print(f"    退出方式: Ctrl+C | 另一终端执行 python scripts/monitor.py --stop")
        print(f"    停止标记: {stop_path}")
    else:
        print(f"[盘中监控] 启动 loop={loop} interval={interval}s")

    exit_reason = "done"
    try:
        while True:
            now = datetime.now()
            if _stop_requested(stop_path):
                exit_reason = "stop_file"
                print(f"[{now}] 收到停止请求，退出持续监控")
                break
            if not force and _session_should_stop(now, session_end):
                exit_reason = "session_end"
                print(f"[{now}] 已过收盘监控时段，退出")
                break

            _run_monitor_round(
                now=now,
                state_path=state_path,
                tgt_path=tgt_path,
                monitor_dir=monitor_dir,
                ops=ops,
                mon=mon,
                risk=risk,
                webhook=webhook,
                fmt=fmt,
                force=force,
            )

            if not loop:
                break
            if _sleep_until_stop(interval, stop_path):
                exit_reason = "stop_file"
                print(f"[{datetime.now()}] 收到停止请求，退出持续监控")
                break
    except KeyboardInterrupt:
        exit_reason = "interrupt"
        print("\n[盘中监控] 用户中断 (Ctrl+C)，退出")

    if exit_reason == "stop_file":
        _clear_stop_file(stop_path)
    print(f"[盘中监控] 已结束 ({exit_reason})")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="盘中持仓监控")
    parser.add_argument("--loop", action="store_true", help="循环监控直至收盘或收到停止请求")
    parser.add_argument("--interval", type=int, default=None, help="轮询间隔（秒）")
    parser.add_argument(
        "--stop",
        action="store_true",
        help="请求正在运行的 loop 监控退出（写入停止标记文件）",
    )
    parser.add_argument(
        "--stop-file",
        default=None,
        help="停止标记文件路径（默认见 ops.yaml monitor.stop_file）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="测试模式：非交易时段/收盘后也执行一轮监控",
    )
    args = parser.parse_args()

    if args.stop:
        request_monitor_stop(stop_file=args.stop_file)
        raise SystemExit(0)

    raise SystemExit(
        main(
            loop=args.loop,
            interval_sec=args.interval,
            stop_file=args.stop_file,
            force=args.force,
        )
    )
