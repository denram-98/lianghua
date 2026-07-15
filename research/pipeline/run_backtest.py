"""回测编排：信号 → 权重 → 回测 → 绩效报告。

运行：python research/pipeline/run_backtest.py
"""
from __future__ import annotations

from _common import (
    build_target_weights,
    build_tradable_universe,
    ensure_report_dir,
    load_experiment,
    load_prices,
    make_cost_model,
    make_strategy,
)
from quant.features.signal_generation import generate_strategy_scores


def main() -> None:
    from quant.backtest import BacktestEngine
    from quant.metrics import performance_summary, write_report

    exp = load_experiment()
    bt_cfg = exp.get("backtest", {})
    s_cfg = exp["strategy"]
    name = s_cfg.get("name", "strategy")
    n_hold = int(s_cfg.get("n_holdings", 40))

    print("[1/4] 加载数据 ...")
    prices = load_prices()
    prices = build_tradable_universe(prices)

    print("[2/4] 生成信号与目标权重 ...")
    strat = make_strategy()
    signals = generate_strategy_scores(strat, prices, strategy_cfg=s_cfg, profile="research")
    target_weights = build_target_weights(prices, signals, strategy_cfg=s_cfg)
    print(f"      调仓日数: {target_weights['date'].nunique()}")

    print("[3/4] 运行回测 ...")
    engine = BacktestEngine(
        cost_model=make_cost_model(stress=False),
        initial_cash=float(bt_cfg.get("initial_cash", 1.0)),
    )
    result = engine.run(prices, target_weights)

    print("[4/4] 生成报告 ...")
    summary = performance_summary(result.daily_returns, name=name)
    print("\n=== 绩效摘要 ===")
    print(summary)

    out = ensure_report_dir("backtest", name)
    write_report(
        result,
        out_dir=out.parent,
        name=name,
        extra={
            "strategy": name,
            "n_holdings": n_hold,
            "config": str(exp),
        },
    )
    print(f"\n报告目录: {out}")


if __name__ == "__main__":
    main()
