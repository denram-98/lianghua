"""日内策略回测编排（5 分钟 bar）。

运行：python research/pipeline/run_intraday_backtest.py
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from quant.backtest.intraday_engine import IntradayBacktestEngine
from quant.features.ops_orchestration.reports import ensure_report_dir
from quant.metrics import performance_summary, write_report

from research.intraday import (
    build_intraday_universe,
    intraday_signals_to_weights,
    load_intraday_experiment,
    load_intraday_prices,
)
from research.intraday.strategy_factory import make_intraday_strategy


def main() -> None:
    exp = load_intraday_experiment()
    s_cfg = exp["strategy"]
    i_cfg = exp.get("intraday", {})
    bt_cfg = exp.get("backtest", {})
    name = s_cfg.get("name", "intraday_momentum")
    n_hold = int(s_cfg.get("n_holdings", 20))

    print("[1/4] 加载 5 分钟行情（不聚合日线）...")
    prices = load_intraday_prices()
    print(
        f"      {prices['date'].min()} ~ {prices['date'].max()}, "
        f"{prices['code'].nunique()} 只, {len(prices):,} bars"
    )

    print("[2/4] 构建日内可交易池...")
    prices = build_intraday_universe(prices)
    tradable_bars = int(prices["tradeable"].sum())
    print(f"      可交易 bar: {tradable_bars:,} / {len(prices):,}")

    print("[3/4] 生成日内信号与目标权重...")
    strat = make_intraday_strategy()
    signals = strat.generate_signals(prices)
    target_weights = intraday_signals_to_weights(
        prices,
        signals,
        n_holdings=n_hold,
    )
    print(
        f"      信号 bar 数: {signals['date'].nunique()}, "
        f"调仓事件: {len(target_weights):,}"
    )

    print("[4/4] 运行日内回测...")
    from research.pipeline._common import make_cost_model

    engine = IntradayBacktestEngine(
        cost_model=make_cost_model(stress=False),
        initial_cash=float(bt_cfg.get("initial_cash", 1.0)),
        flat_at_close=bool(i_cfg.get("flat_at_close", s_cfg.get("flat_at_close", True))),
    )
    result = engine.run(prices, target_weights)

    summary = performance_summary(result.daily_returns, name=name)
    print("\n=== 绩效摘要（按日聚合净值）===")
    print(summary)
    print(f"bar 数: {result.metadata.get('n_bars')}, 调仓: {result.metadata.get('n_rebalances')}")

    out = ensure_report_dir("backtest", "intraday", name, profile="research")
    write_report(
        result,
        out_dir=out.parent.parent,
        name=f"intraday/{name}",
        extra={
            "mode": "intraday_5min",
            "n_holdings": n_hold,
            "lookback_bars": s_cfg.get("lookback_bars"),
            "rebalance_bars": s_cfg.get("rebalance_bars"),
            "flat_at_close": i_cfg.get("flat_at_close", True),
        },
    )
    bar_nav = out / "nav_bars.csv"
    result.nav.to_csv(bar_nav, header=["nav"])
    print(f"\n报告目录: {out}")
    print(f"分钟净值: {bar_nav}")


if __name__ == "__main__":
    main()
