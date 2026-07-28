"""按指定因子日重算目标权重并在其下一交易日开盘执行（用于纠错重跑）。

用法:
    python scripts/replay_signal_execute.py --signal-date 2026-06-09
    python scripts/replay_signal_execute.py --signal-date 2026-06-09 --restore-from-trades

--signal-date 为因子计算截止日；决策/执行日为下一交易日（当日开盘价）。
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.common.config import load_experiment, load_ops_config, resolve_repo_path
from quant.data.calendar import next_trading_day_after
from quant.features.data_ingestion import build_tradable_universe, load_prices_from_experiment
from quant.features.paper_trading import run_paper_daily_update
from quant.paper.portfolio import PortfolioState, load_state, mark_to_market, save_state


def _restore_state_at_decision_eod(
    state_path: Path,
    decision_date: str,
    prices: pd.DataFrame,
    *,
    nav_hist_path: Path,
) -> PortfolioState:
    """将组合回滚到 decision_date 收盘后（当日开盘调仓已完成）。"""
    decision_key = pd.Timestamp(decision_date).strftime("%Y-%m-%d")
    daily_root = resolve_repo_path("final work/reports/daily")
    trades_path = daily_root / decision_key / "actual_trades.csv"
    if not trades_path.exists():
        raise FileNotFoundError(f"缺少成交记录: {trades_path}")

    trades = pd.read_csv(trades_path, dtype={"code": str})
    trades["code"] = trades["code"].astype(str).str.zfill(6)
    trades = trades[trades["status"] == "filled"]
    if trades.empty:
        raise RuntimeError(f"{trades_path} 无 filled 成交，无法重建持仓")

    prev_signal = pd.Timestamp(trades["signal_date"].iloc[0]).strftime("%Y-%m-%d")
    execute_key = pd.Timestamp(trades["execute_date"].iloc[0]).strftime("%Y-%m-%d")
    if execute_key != prev_signal:
        raise RuntimeError(
            f"成交日 {execute_key} 与决策日 {prev_signal} 不一致，请检查 {trades_path}"
        )

    holdings: dict[str, float] = {}
    for _, row in trades.iterrows():
        code = row["code"]
        shares = float(row["shares"])
        if row["side"] == "buy":
            holdings[code] = holdings.get(code, 0.0) + shares
        else:
            holdings[code] = holdings.get(code, 0.0) - shares
    holdings = {c: s for c, s in holdings.items() if s > 1e-9}

    state = PortfolioState(
        nav=1.0,
        cash=0.0,
        holdings=holdings,
        last_signal_date=prev_signal,
        last_execute_date=execute_key,
        open_nav=None,
        open_nav_date=None,
        initial_nav=1.0,
    )
    state = mark_to_market(state, prices, pd.Timestamp(decision_date))

    save_state(state_path, state)

    if nav_hist_path.exists():
        hist = pd.read_csv(nav_hist_path, parse_dates=["date"])
        hist = hist[hist["date"] <= pd.Timestamp(decision_date)]
        if hist.empty or hist["date"].max() < pd.Timestamp(decision_date):
            hist = pd.concat(
                [
                    hist,
                    pd.DataFrame(
                        [{"date": pd.Timestamp(decision_date), "nav": state.nav}]
                    ),
                ],
                ignore_index=True,
            )
        else:
            hist.loc[hist["date"] == pd.Timestamp(decision_date), "nav"] = state.nav
        hist.to_csv(nav_hist_path, index=False)

    _log(
        f"[回滚] 决策日={decision_date} 收盘后 "
        f"NAV={state.nav:.6f} 持仓={len(state.holdings)} "
        f"last_signal={state.last_signal_date} last_execute={state.last_execute_date}"
    )
    return state


def _prices_through_signal_date(prices: pd.DataFrame, signal_date: str) -> pd.DataFrame:
    end = pd.Timestamp(signal_date)
    out = prices[prices["date"] <= end].copy()
    if out.empty:
        raise RuntimeError(f"行情在 {signal_date} 之前为空")
    return out


def _generate_target_weights(signal_date: str, prices: pd.DataFrame) -> Path:
    """复用 run_daily_prep 逻辑，但强制信号日并写入报告目录。"""
    from quant.features.portfolio_construction import (
        build_target_weights,
        hold_review_weights_for_date,
    )
    from quant.features.paper_trading import load_state
    from quant.features.signal_generation import generate_strategy_scores, make_strategy
    from quant.features.ops_orchestration.reports import ensure_report_dir

    exp_cfg = load_experiment()
    s_cfg = exp_cfg["strategy"]
    p_cfg = exp_cfg.get("portfolio", {})
    n_hold = int(s_cfg.get("n_holdings", 40))
    mode = str(p_cfg.get("rebalance_mode", "full")).lower()

    prices = _prices_through_signal_date(prices, signal_date)
    prices = build_tradable_universe(prices)
    signal_ts = pd.Timestamp(signal_date)

    strat = make_strategy()
    signals = generate_strategy_scores(strat, prices, portfolio_cfg=p_cfg)

    ops = load_ops_config()
    state_path = resolve_repo_path(
        ops.get("paths", {}).get(
            "paper_state", "final work/reports/paper/portfolio_state.json"
        )
    )
    state = load_state(state_path)
    previous_codes = set(state.holdings.keys())

    if mode == "hold_review":
        today_w = hold_review_weights_for_date(
            prices,
            signals,
            signal_ts,
            previous_codes=previous_codes,
            n_holdings=n_hold,
            hold_buffer=int(p_cfg.get("hold_buffer", 0)),
            factor_weights=s_cfg.get("factor_weights"),
        )
    else:
        target_weights = build_target_weights(
            prices,
            signals,
            strategy_cfg=s_cfg,
            portfolio_cfg=p_cfg,
            previous_codes=previous_codes,
        )
        today_w = target_weights[target_weights["date"] == signal_ts]

    if today_w.empty:
        raise RuntimeError(f"因子日 {signal_date} 未生成目标权重")

    decision_date = next_trading_day_after(signal_date)
    report_day = pd.Timestamp(decision_date).strftime("%Y-%m-%d")
    out = ensure_report_dir("daily", report_day)
    out_path = out / "target_weights.csv"
    today_w = today_w.copy()
    today_w["date"] = pd.Timestamp(decision_date)
    today_w.to_csv(out_path, index=False)
    _log(
        f"[信号] {len(today_w)} 只, 因子日 {signal_date} "
        f"→ 决策/执行日 {report_day} → {out_path}"
    )
    return out_path


def _archive_bad_run(daily_root: Path, execute_date: str) -> None:
    bad_dir = daily_root / execute_date
    if not bad_dir.exists():
        return
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive = daily_root / f"{execute_date}.bad_{stamp}"
    shutil.move(str(bad_dir), str(archive))
    _log(f"[归档] 旧报告目录 → {archive}")


def _log(msg: str) -> None:
    print(msg, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="按因子日重算并在下一交易日开盘执行")
    parser.add_argument("--signal-date", required=True, help="信号日 YYYY-MM-DD")
    parser.add_argument(
        "--restore-from-trades",
        action="store_true",
        help="从 actual_trades 重建 signal_date 收盘持仓（纠错重跑时推荐）",
    )
    parser.add_argument(
        "--skip-execute",
        action="store_true",
        help="仅回滚+生成目标权重，不执行仿真调仓",
    )
    args = parser.parse_args()

    signal_date = pd.Timestamp(args.signal_date).strftime("%Y-%m-%d")
    execute_date = pd.Timestamp(next_trading_day_after(signal_date)).strftime("%Y-%m-%d")

    ops = load_ops_config()
    paths = ops.get("paths", {})
    state_path = resolve_repo_path(paths.get("paper_state", "final work/reports/paper/portfolio_state.json"))
    nav_hist_path = resolve_repo_path(paths.get("nav_history", "final work/reports/paper/nav_history.csv"))
    daily_root = resolve_repo_path(paths.get("daily_reports", "final work/reports/daily"))

    prices = load_prices_from_experiment()
    prices["date"] = pd.to_datetime(prices["date"])
    n_sig = prices[prices["date"] == signal_date]["code"].nunique()
    n_total = prices["code"].nunique()
    _log(f"[检查] {signal_date} 行情覆盖 {n_sig}/{n_total}")
    if n_sig < n_total:
        _log(f"!! 警告: {signal_date} 未全覆盖，信号可能不完整")

    n_exec = prices[prices["date"] == execute_date]["code"].nunique()
    _log(f"[检查] {execute_date} 行情覆盖 {n_exec}/{n_total}（执行需要开盘价）")
    if n_exec < n_total * 0.9:
        _log(f"!! 警告: {execute_date} 行情不全，部分成交可能被 blocked")

    if args.restore_from_trades:
        _restore_state_at_decision_eod(
            state_path, execute_date, prices, nav_hist_path=nav_hist_path
        )
    else:
        state = load_state(state_path)
        if state.last_signal_date == execute_date:
            prev = pd.Timestamp(execute_date) - pd.Timedelta(days=1)
            state.last_signal_date = prev.strftime("%Y-%m-%d")
            save_state(state_path, state)
            _log(f"[回滚] 清除已处理标记, last_signal_date → {state.last_signal_date}")

    _archive_bad_run(daily_root, execute_date)
    stale_tgt = daily_root / execute_date / "target_weights.csv"
    if stale_tgt.exists():
        stale_tgt.unlink()
        _log(f"[清理] 删除旧目标权重 {stale_tgt}")
    _log("[信号] 正在计算目标权重（全历史因子，约 1～3 分钟）...")
    _generate_target_weights(signal_date, prices)

    if args.skip_execute:
        _log("[完成] 已生成目标权重，未执行调仓（--skip-execute）")
        return 0

    _log("[执行] 仿真调仓...")
    rc = run_paper_daily_update(ops=ops, day=execute_date)
    _log(f"[完成] paper_apply exit={rc}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
