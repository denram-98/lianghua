"""盘前统一编排：交易日检查 → 拉数 → 盘前决策（调仓在 09:31 open_execute）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from quant.common.config import load_data_config, load_ops_config, resolve_repo_path
from quant.data import is_trading_day
from quant.data.fetchers import resolve_tushare_token
from quant.ops.run_safety import (
    RunContext,
    atomic_write_json,
    send_critical_failure,
    validate_ops_config,
)

from .daily import run_daily_prep


def _log(log_path: Path, msg: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}\n"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line)
    print(msg)


def _append_log_line(log_path: Path, msg: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now().isoformat(timespec='seconds')}]   {msg}\n"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line)


def _subprocess_env() -> dict[str, str]:
    """子进程继承环境，并确保 Token 与无缓冲日志可用。"""
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    if not resolve_tushare_token(env.get("TUSHARE_TOKEN")):
        cfg = load_data_config()
        token = resolve_tushare_token(cfg.get("tushare_token"))
        if token:
            env["TUSHARE_TOKEN"] = token
    return env


def _run_subprocess_step(
    name: str,
    cmd: list[str],
    log_path: Path,
    cwd: Path,
    *,
    stream_output: bool = True,
    env: dict[str, str] | None = None,
) -> tuple[bool, str]:
    _log(log_path, f"START {name}")
    try:
        if not stream_output:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.stdout:
                for line in proc.stdout.strip().splitlines():
                    _log(log_path, f"  {line}")
            if proc.stderr:
                for line in proc.stderr.strip().splitlines():
                    _log(log_path, f"  ERR {line}")
            ok = proc.returncode == 0
            status = "OK" if ok else "FAIL"
            _log(log_path, f"{status} {name} (exit={proc.returncode})")
            err = proc.stderr.strip() or proc.stdout.strip() or ""
            return ok, err[:500]

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        collected: list[str] = []
        line_buf = ""
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            sys.stdout.write(text)
            sys.stdout.flush()
            line_buf += text
            while "\n" in line_buf:
                line, line_buf = line_buf.split("\n", 1)
                stripped = line.strip()
                if stripped:
                    collected.append(stripped)
                    _append_log_line(log_path, stripped)
        proc.wait()
        ok = proc.returncode == 0
        status = "OK" if ok else "FAIL"
        _log(log_path, f"{status} {name} (exit={proc.returncode})")
        if ok:
            return True, ""
        err = "\n".join(collected[-10:]) if collected else f"exit={proc.returncode}"
        return False, err[:500]
    except Exception as e:
        _log(log_path, f"FAIL {name}: {e}")
        return False, str(e)


def _write_last_run(path: Path, payload: dict) -> None:
    atomic_write_json(path, payload)


def run_morning_orchestration(*, use_inprocess_daily: bool = True) -> int:
    """盘前主编排入口。

    use_inprocess_daily: True 时直接调用 run_daily_prep，False 时子进程跑 run_daily.py（兼容旧调度）。
    """
    from quant.common.config import get_repo_root

    repo = get_repo_root()
    ops = load_ops_config()
    validate_ops_config(ops)
    paths = ops.get("paths", {})
    day = datetime.now().strftime("%Y-%m-%d")
    log_path = resolve_repo_path(paths.get("trading_logs", "logs/trading")) / f"{day}.log"
    last_run_path = resolve_repo_path(
        paths.get("last_run", "final work/reports/ops/last_run.json")
    )
    context = RunContext.create("morning", day)

    steps: list[dict] = []
    all_ok = True

    if ops.get("schedule", {}).get("skip_non_trading_days", True):
        if not is_trading_day(datetime.now().date()):
            _log(log_path, "SKIP 非交易日")
            _write_last_run(
                last_run_path,
                {
                    "date": day,
                    "skipped": True,
                    "reason": "non_trading_day",
                    "steps": [],
                    "ok": True,
                },
            )
            return 0

    _log(log_path, f"=== 盘前编排开始 run_id={context.run_id} ===")
    py = sys.executable

    _log(
        log_path,
        "  盘前轻量拉数（仅补上一交易日 K 线；元数据/财务请用菜单 1 或 enrich_financials.py）",
    )
    ok, err = _run_subprocess_step(
        "fetch_market_data",
        [py, str(repo / "scripts" / "fetch_market_data.py"), "--morning"],
        log_path,
        repo,
        env=_subprocess_env(),
    )
    steps.append({"name": "fetch_market_data", "ok": ok, "error": err})
    all_ok = all_ok and ok

    if use_inprocess_daily:
        _log(log_path, "START run_daily (in-process)")
        try:
            rc = run_daily_prep()
            ok = rc == 0
            err = "" if ok else f"exit={rc}"
            _log(log_path, f"{'OK' if ok else 'FAIL'} run_daily (in-process)")
        except Exception as e:
            ok = False
            err = str(e)
            _log(log_path, f"FAIL run_daily: {e}")
    else:
        ok, err = _run_subprocess_step(
            "run_daily",
            [py, str(repo / "final work" / "pipeline" / "run_daily.py")],
            log_path,
            repo,
        )
    steps.append({"name": "run_daily", "ok": ok, "error": err})
    all_ok = all_ok and ok

    _log(
        log_path,
        "  仿真调仓已移至 scripts/run_open_execute.py（工作日 09:31，当日开盘价）",
    )

    _write_last_run(
        last_run_path,
        {
            **context.as_dict(),
            "date": day,
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "skipped": False,
            "ok": all_ok,
            "steps": steps,
            "target_weights": str(
                resolve_repo_path(paths.get("daily_reports", "final work/reports/daily"))
                / day
                / "target_weights.csv"
            ),
            "paper_state": str(
                resolve_repo_path(
                    paths.get("paper_state", "final work/reports/paper/portfolio_state.json")
                )
            ),
        },
    )

    _log(log_path, f"=== 盘前编排结束 ok={all_ok} ===")
    if not all_ok:
        send_critical_failure(ops, context, next((s["error"] for s in steps if not s["ok"]), "unknown"))
    return 0 if all_ok else 1
