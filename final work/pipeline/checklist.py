"""量化流程质量检查：数据、可交易性、成本压测、信号滞后。

运行：python "final work/pipeline/checklist.py"
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

import pandas as pd

from _common import (
    build_tradable_universe,
    ensure_report_dir,
    load_experiment,
    load_prices,
    make_cost_model,
    make_strategy,
    signals_to_target_weights,
)


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str


def check_data_quality(prices: pd.DataFrame) -> CheckResult:
    if prices.empty:
        return CheckResult("data_non_empty", False, "数据为空")
    miss = prices.isnull().mean().max()
    if miss > 0.05:
        return CheckResult("data_missing_rate", False, f"缺失率 {miss:.2%} > 5%")
    required = {
        "date", "code", "open", "high", "low", "close",
        "volume", "amount", "adj_factor", "is_suspended", "is_st", "industry",
    }
    missing = required - set(prices.columns)
    if missing:
        return CheckResult("data_columns", False, f"缺少列: {missing}")
    return CheckResult("data_quality", True, "数据字段与缺失率 OK")


def check_metadata_quality(prices: pd.DataFrame) -> CheckResult:
    from quant.data.metadata import metadata_needs_refresh

    if metadata_needs_refresh(prices):
        unknown = (prices["industry"].fillna("UNKNOWN") == "UNKNOWN").mean()
        return CheckResult(
            "metadata_quality",
            False,
            f"行业多为 UNKNOWN ({unknown:.1%})，且缺少 ST 标记",
        )
    return CheckResult("metadata_quality", True, "ST/行业元数据已填充")


def check_tradeable_coverage(prices: pd.DataFrame) -> CheckResult:
    prices = build_tradable_universe(prices)
    ratio = prices["tradeable"].mean()
    if ratio < 0.1:
        return CheckResult(
            "tradeable_ratio", False, f"可交易比例过低: {ratio:.1%}"
        )
    if ratio > 0.95:
        return CheckResult(
            "tradeable_ratio", False, f"可交易比例异常高: {ratio:.1%}"
        )
    return CheckResult("tradeable_coverage", True, f"可交易比例 {ratio:.1%}")


def check_signal_lag(prices: pd.DataFrame, target_weights: pd.DataFrame) -> CheckResult:
    """目标权重日期应不晚于价格最大日期（T 日信号 T+1 成交由引擎保证）。"""
    if target_weights.empty:
        return CheckResult("signal_lag", False, "目标权重为空")
    max_price = prices["date"].max()
    max_w = target_weights["date"].max()
    if max_w > max_price:
        return CheckResult(
            "signal_lag", False, f"权重日期 {max_w} 晚于行情 {max_price}"
        )
    return CheckResult("signal_lag", True, "权重日期与行情对齐")


def check_cost_stress(prices: pd.DataFrame, target_weights: pd.DataFrame) -> CheckResult:
    from quant.backtest import BacktestEngine
    from quant.metrics import performance_summary

    engine = BacktestEngine(
        cost_model=make_cost_model(stress=True),
        initial_cash=1.0,
    )
    result = engine.run(prices, target_weights)
    summary = performance_summary(result.daily_returns, name="stress")
    ann = float(summary.get("annual_return", 0))
    if ann <= 0:
        return CheckResult(
            "cost_stress", False, f"成本翻倍后年化收益 {ann:.2%} ≤ 0"
        )
    return CheckResult("cost_stress", True, f"成本翻倍后年化收益 {ann:.2%}")


def main() -> None:
    exp = load_experiment()
    s_cfg = exp["strategy"]
    name = s_cfg.get("name", "strategy")
    n_hold = int(s_cfg.get("n_holdings", 40))

    print("=== Final Work 质量检查 ===\n")
    prices = load_prices()
    prices_uni = build_tradable_universe(prices)

    strat = make_strategy()
    signals = strat.generate_signals(prices_uni)
    target_weights = signals_to_target_weights(
        prices_uni, signals, n_holdings=n_hold
    )

    results = [
        check_data_quality(prices),
        check_metadata_quality(prices),
        check_tradeable_coverage(prices),
        check_signal_lag(prices_uni, target_weights),
        check_cost_stress(prices_uni, target_weights),
    ]

    out = ensure_report_dir("checklist")
    rows = [{"check": r.name, "passed": r.passed, "detail": r.detail} for r in results]
    pd.DataFrame(rows).to_csv(out / f"{name}_checklist.csv", index=False)

    all_ok = True
    for r in results:
        status = "PASS" if r.passed else "FAIL"
        print(f"  [{status}] {r.name}: {r.detail}")
        if not r.passed:
            all_ok = False

    print(f"\n结果已写入: {out / f'{name}_checklist.csv'}")
    if not all_ok:
        sys.exit(1)
    print("\n全部检查通过。")


if __name__ == "__main__":
    main()
