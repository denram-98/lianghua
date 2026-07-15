"""仿真审计编排：全历史回测并写入研究侧 journal。

运行：python research/pipeline/run_paper.py
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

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
    from quant.metrics import performance_summary

    exp = load_experiment()
    s_cfg = exp["strategy"]
    name = s_cfg.get("name", "strategy")
    n_hold = int(s_cfg.get("n_holdings", 40))

    print("[仿真审计] 加载数据并回测 ...")
    prices = load_prices()
    prices = build_tradable_universe(prices)
    strat = make_strategy()
    signals = generate_strategy_scores(strat, prices, strategy_cfg=s_cfg, profile="research")
    target_weights = build_target_weights(prices, signals, strategy_cfg=s_cfg)

    engine = BacktestEngine(
        cost_model=make_cost_model(stress=False),
        initial_cash=float(exp.get("backtest", {}).get("initial_cash", 1.0)),
    )
    result = engine.run(prices, target_weights)
    summary = performance_summary(result.daily_returns, name=name)

    today = datetime.now().strftime("%Y-%m-%d")
    out = ensure_report_dir("paper")
    journal = out / "journal.csv"
    row = {
        "date": today,
        "strategy": name,
        "nav_end": float(result.nav.iloc[-1]) if len(result.nav) else 1.0,
        "annual_return": float(summary.get("annual_return", 0)),
        "sharpe": float(summary.get("sharpe", 0)),
        "max_drawdown": float(summary.get("max_drawdown", 0)),
        "note": "research_paper_audit",
    }
    new_row = pd.DataFrame([row])
    if journal.exists():
        pd.concat([pd.read_csv(journal), new_row], ignore_index=True).to_csv(
            journal, index=False
        )
    else:
        new_row.to_csv(journal, index=False)

    snap = ensure_report_dir("paper", today)
    result.nav.to_csv(snap / "nav.csv", header=["nav"])
    target_weights[target_weights["date"] == target_weights["date"].max()].to_csv(
        snap / "target_weights.csv", index=False
    )

    min_weeks = int(exp.get("paper", {}).get("min_weeks", 8))
    n_runs = len(pd.read_csv(journal)) if journal.exists() else 1
    print(f"\n审计日志: {journal}（累计 {n_runs} 次运行）")
    print(f"Go-Live 建议: 连续运行 ≥ {min_weeks} 周后再考虑实盘")
    print(summary)


if __name__ == "__main__":
    main()
