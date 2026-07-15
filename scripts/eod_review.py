"""盘后复盘：对比目标权重与仿真成交，生成日报。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from quant.data import is_trading_day
from quant.common.config import load_ops_config, resolve_repo_path
from quant.features.paper_trading import load_state
from quant.paper.portfolio import _nav_history_date_key
from quant.features.risk_control import weight_drift_top5


def daily_summary(trades: pd.DataFrame, target_weights: pd.DataFrame) -> dict:
    if trades.empty:
        return {"n_trades": 0, "n_filled": 0, "filled_ratio": 0.0, "total_amount": 0.0}
    filled = trades[trades["status"] == "filled"] if "status" in trades.columns else trades
    return {
        "n_trades": len(trades),
        "n_filled": len(filled),
        "filled_ratio": len(filled) / max(len(trades), 1),
        "total_amount": float(filled["amount"].sum()) if "amount" in filled.columns else 0.0,
    }


def main() -> int:
    ops = load_ops_config()
    if ops.get("schedule", {}).get("skip_non_trading_days", True):
        if not is_trading_day(datetime.now().date()):
            print("[盘后复盘] 非交易日，跳过")
            return 0

    now = datetime.now()
    day = now.strftime("%Y-%m-%d")
    paths = ops.get("paths", {})
    out_dir = resolve_repo_path(paths.get("daily_reports", "final work/reports/daily")) / day
    state_path = resolve_repo_path(paths.get("paper_state", "final work/reports/paper/portfolio_state.json"))
    nav_hist = resolve_repo_path(paths.get("nav_history", "final work/reports/paper/nav_history.csv"))

    print(f"[盘后复盘] 开始: {now}")

    tgt_path = out_dir / "target_weights.csv"
    trades_path = out_dir / "actual_trades.csv"
    if not tgt_path.exists():
        print(f"!! 找不到今日目标 {tgt_path}")
        return 1

    tgt = pd.read_csv(tgt_path)
    trades = pd.read_csv(trades_path) if trades_path.exists() else pd.DataFrame()
    state = load_state(state_path)

    summary = daily_summary(trades, tgt)
    nav_today = state.nav
    nav_prev = None
    daily_return = None
    if nav_hist.exists():
        hist = pd.read_csv(nav_hist)
        hist["date"] = hist["date"].map(_nav_history_date_key)
        prev_rows = hist[hist["date"] < day]
        if not prev_rows.empty:
            nav_prev = float(prev_rows.iloc[-1]["nav"])
            if nav_prev > 0:
                daily_return = (nav_today - nav_prev) / nav_prev

    drifts = weight_drift_top5(tgt, state.holdings, None)

    lines = [
        f"# 日报 {day}",
        "",
        "## 组合",
        f"- 仿真 NAV: {nav_today:.6f}",
        f"- 持仓数: {len(state.holdings)}",
    ]
    if daily_return is not None:
        lines.append(f"- 日收益: {daily_return:.2%}")
    lines.extend(
        [
            "",
            "## 成交情况",
            f"- 计划标的: {len(tgt)}",
            f"- 成交笔数: {summary.get('n_filled', 0)} / {summary.get('n_trades', 0)}",
            f"- 成交率: {summary.get('filled_ratio', 0):.2%}",
            f"- 成交金额: {summary.get('total_amount', 0):.2f}",
            "",
            "## 权重偏离 Top5",
        ]
    )
    if drifts:
        for code, aw, tw, d in drifts:
            lines.append(f"- {code}: 实际 {aw:.2%} / 目标 {tw:.2%} / 偏离 {d:.2%}")
    else:
        lines.append("- （无持仓或无法计算）")
    lines.extend(
        [
            "",
            "## 状态",
            f"- 最近调仓信号日: {state.last_signal_date or '无'}",
            f"- 最近执行日: {state.last_execute_date or '无'}",
            "",
        ]
    )

    report_path = out_dir / "eod_summary.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"日报: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
