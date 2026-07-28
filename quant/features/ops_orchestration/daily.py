"""盘前日常：数据预检 + 目标权重（单一实现）。"""
from __future__ import annotations

import sys
from datetime import datetime

import pandas as pd

from quant.common.config import load_experiment, load_ops_config, resolve_repo_path
from quant.data import decision_trading_day, signal_reference_trading_day
from quant.features.data_ingestion import (
    build_tradable_universe,
    load_prices_from_experiment,
    precheck_data,
    prices_through_signal_day,
)
from quant.features.paper_trading import load_state
from quant.features.portfolio_construction import (
    build_target_weights,
    hold_review_weights_for_date,
)
from quant.features.signal_generation import generate_strategy_scores, make_strategy
from quant.ops.run_safety import atomic_write_csv, validate_experiment_config, validate_ops_config

from .reports import ensure_report_dir


def run_daily_prep() -> int:
    exp_cfg = load_experiment()
    validate_experiment_config(exp_cfg)
    validate_ops_config(load_ops_config())
    s_cfg = exp_cfg["strategy"]
    p_cfg = exp_cfg.get("portfolio", {})
    n_hold = int(s_cfg.get("n_holdings", 40))
    mode = str(p_cfg.get("rebalance_mode", "full")).lower()

    print(f"[盘前] 开始: {datetime.now()} (rebalance_mode={mode})")

    print("[1/4] 加载行情 ...")
    prices = load_prices_from_experiment()
    decision_date = decision_trading_day()
    signal_date = signal_reference_trading_day()
    prices = prices_through_signal_day(prices)
    print(
        f"    因子截止日 {pd.Timestamp(signal_date).date()} "
        f"→ 决策/执行日 {pd.Timestamp(decision_date).date()}（当日开盘价）"
    )

    daily_cfg = exp_cfg.get("daily", {})
    skip_stale = bool(daily_cfg.get("skip_staleness_check", False))

    print("[2/4] 数据预检 ...")
    financial_cfg = s_cfg.get("financial_factor", {})
    errors = precheck_data(
        prices,
        skip_staleness=skip_stale,
        require_financials=float(s_cfg.get("factor_weights", {}).get("value", 0)) > 0,
        min_financial_coverage=float(
            exp_cfg.get("data", {})
            .get("financial", {})
            .get("min_latest_coverage", 0.80)
        ),
        min_financial_metrics=int(financial_cfg.get("min_metrics_per_stock", 3)),
    )
    if errors:
        print("!! 数据异常:")
        for e in errors:
            print(f"   - {e}")
        return 1
    print("    OK")

    print("[3/4] 构建可交易股票池 ...")
    prices = build_tradable_universe(prices)

    print("[4/4] 生成目标权重 ...")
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
            signal_date,
            previous_codes=previous_codes,
            n_holdings=n_hold,
            hold_buffer=int(p_cfg.get("hold_buffer", 0)),
            factor_weights=s_cfg.get("factor_weights"),
        )
        if today_w.empty:
            print("    持有审查：无可交易标的 → 维持现有持仓")
        else:
            kept = len(set(state.holdings) & set(today_w["code"]))
            print(
                f"    持有审查: {len(today_w)} 只 "
                f"(延续 {kept} 只, 因子日 {pd.Timestamp(signal_date).date()}, "
                f"决策日 {pd.Timestamp(decision_date).date()})"
            )
    else:
        target_weights = build_target_weights(
            prices,
            signals,
            strategy_cfg=s_cfg,
            portfolio_cfg=p_cfg,
            previous_codes=previous_codes,
        )
        last_date = target_weights["date"].max() if not target_weights.empty else None
        today_w = (
            target_weights[target_weights["date"] == last_date]
            if last_date is not None
            else target_weights
        )
        if today_w.empty:
            print("    无目标权重 → 维持现有持仓")
        else:
            print(
                f"    目标权重: {len(today_w)} 只 "
                f"(决策日 {pd.Timestamp(decision_date).date()})"
            )

    day = pd.Timestamp(decision_date).strftime("%Y-%m-%d")
    out = ensure_report_dir("daily", day)
    if not today_w.empty:
        today_w = today_w.copy()
        today_w["date"] = pd.Timestamp(decision_date)
        atomic_write_csv(out / "target_weights.csv", today_w)
        print(f"    已保存 → {out / 'target_weights.csv'}")

    print(f"[盘前] 完成: {datetime.now()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_daily_prep())
