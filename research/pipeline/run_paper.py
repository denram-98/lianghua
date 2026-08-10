"""仿真审计编排：全历史回测并写入研究侧 journal。

运行：python research/pipeline/run_paper.py
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from _common import (
    alpha_bench_validity_issues,
    build_target_weights,
    build_tradable_universe,
    ensure_report_dir,
    factor_exposure_validity_issues,
    load_experiment,
    load_prices,
    make_cost_model,
    make_risk_limits,
    make_strategy,
    trusted_research_run,
    validate_strategy_data,
)
from quant.factors import policy_sha256
from quant.features.signal_generation import generate_strategy_scores


@trusted_research_run("paper")
def main(*, run_card) -> None:
    from quant.backtest import BacktestEngine
    from quant.metrics import performance_summary
    from quant.paper import (
        replay_hold_review_strategy,
        replay_paper_portfolio,
    )
    from quant.research import (
        DecayMonitorPolicy,
        PortfolioDriftPolicy,
        RiskXRayPolicy,
        StatefulPortfolioDriftEvidence,
        StrategyDecayEvidence,
        analyze_portfolio_drift,
        analyze_risk_xray,
        build_rebalance_notes,
        monitor_decay,
    )

    exp = load_experiment()
    s_cfg = exp["strategy"]
    p_cfg = exp.get("portfolio", {})
    name = s_cfg.get("name", "strategy")
    n_hold = int(s_cfg.get("n_holdings", 40))
    research_cfg = exp.get("research", {})
    bench_cfg = research_cfg.get("alpha_bench")
    decay_cfg = research_cfg.get("decay_monitor")
    drift_cfg = research_cfg.get("portfolio_drift")
    if (
        not isinstance(bench_cfg, dict)
        or not isinstance(decay_cfg, dict)
        or not isinstance(drift_cfg, dict)
    ):
        raise RuntimeError(
            "正式仿真必须配置 research.alpha_bench、"
            "research.decay_monitor 和 research.portfolio_drift"
        )
    decay_policy = DecayMonitorPolicy(
        baseline_start=bench_cfg["fixed_oos_start"],
        baseline_end=bench_cfg["fixed_oos_end"],
        **decay_cfg,
    )

    print("[仿真审计] 加载数据并回测 ...")
    prices = load_prices()
    run_card.record_dataframe("prices", prices)
    run_card.record_artifacts(
        ensure_report_dir("data_quality") / "latest_coverage.json"
    )
    validate_strategy_data(prices)
    prices = build_tradable_universe(prices)
    strat = make_strategy()
    signals = generate_strategy_scores(
        strat, prices, portfolio_cfg=p_cfg, profile="research"
    )
    mode = str(p_cfg.get("rebalance_mode", "full")).lower()
    initial_cash = float(exp.get("backtest", {}).get("initial_cash", 1.0))
    cost_model = make_cost_model(stress=False)
    if mode == "hold_review":
        stateful_replay = replay_hold_review_strategy(
            prices,
            signals,
            cost_model,
            n_holdings=n_hold,
            hold_buffer=int(p_cfg.get("hold_buffer", 0)),
            factor_weights=s_cfg.get("factor_weights"),
            initial_cash=initial_cash,
        )
        result = stateful_replay.result
        replay_ledger = stateful_replay.ledger
        replay_trades = result.trades
        target_weights = stateful_replay.target_weights
        drift_actual_weights = result.weights
        drift_execution_snapshots = stateful_replay.execution_snapshots
        drift_adapter_name = "stateful_hold_review"
    else:
        target_weights = build_target_weights(
            prices, signals, strategy_cfg=s_cfg, portfolio_cfg=p_cfg
        )
        engine = BacktestEngine(
            cost_model=cost_model,
            initial_cash=initial_cash,
        )
        result = engine.run(prices, target_weights)
        replay = replay_paper_portfolio(
            prices,
            target_weights,
            cost_model,
            initial_cash=initial_cash,
        )
        replay_ledger = replay.ledger
        replay_trades = replay.trades
        drift_actual_weights = replay.weights
        drift_execution_snapshots = replay.execution_snapshots
        drift_adapter_name = "full_paper_replay"

    summary = performance_summary(result.daily_returns, name=name)
    max_conservation_error = (
        float(replay_ledger["conservation_error"].abs().max())
        if not replay_ledger.empty
        else 0.0
    )

    today = datetime.now().strftime("%Y-%m-%d")
    out = ensure_report_dir("paper")
    journal = out / "journal.csv"
    row = {
        "date": today,
        "run_id": run_card.run_id,
        "run_card_path": str(run_card.card_path),
        "strategy": name,
        "nav_end": float(result.nav.iloc[-1]) if len(result.nav) else 1.0,
        "annual_return": float(summary.get("annual_return", 0)),
        "sharpe": float(summary.get("sharpe", 0)),
        "max_drawdown": float(summary.get("max_drawdown", 0)),
        "max_conservation_error": max_conservation_error,
        "blocked_orders": (
            int((replay_trades["status"] == "blocked").sum())
            if not replay_trades.empty
            else 0
        ),
        "note": "research_paper_audit",
    }
    new_row = pd.DataFrame([row])
    if journal.exists():
        pd.concat([pd.read_csv(journal), new_row], ignore_index=True).to_csv(
            journal, index=False
        )
    else:
        new_row.to_csv(journal, index=False)

    snap = run_card.output_dir
    result.nav.to_csv(snap / "nav.csv", header=["nav"])
    replay_ledger.to_csv(snap / "paper_ledger.csv", index=False)
    replay_trades.to_csv(snap / "paper_trades.csv", index=False)
    if not target_weights.empty:
        target_weights[
            target_weights["date"] == target_weights["date"].max()
        ].to_csv(snap / "target_weights.csv", index=False)
    notes_result = build_rebalance_notes(
        target_weights,
        replay_trades,
        replay_ledger,
        run_id=run_card.run_id,
        rebalance_mode=mode,
        n_holdings=n_hold,
        hold_buffer=int(p_cfg.get("hold_buffer", 0)),
    )
    notes_artifacts = notes_result.write(snap)
    risk_cfg = exp.get("research", {}).get("risk_xray")
    if not isinstance(risk_cfg, dict):
        raise RuntimeError("正式仿真必须配置 research.risk_xray")
    detailed_mode = mode == "hold_review"
    risk_result = analyze_risk_xray(
        result.weights,
        result.daily_returns,
        prices,
        turnover=result.turnover,
        cost=result.cost,
        ledger=replay_ledger if detailed_mode else None,
        trades=replay_trades if detailed_mode else result.trades,
        limits=make_risk_limits(),
        policy=RiskXRayPolicy(**risk_cfg),
        run_id=run_card.run_id,
        validity_issues=factor_exposure_validity_issues(exp, prices),
    )
    risk_artifacts = risk_result.write(snap)
    decay_result = monitor_decay(
        StrategyDecayEvidence(
            daily_returns=result.daily_returns,
            strategy_ref=name,
            strategy_sha256=policy_sha256(s_cfg),
        ),
        policy=decay_policy,
        run_id=run_card.run_id,
        validity_issues=alpha_bench_validity_issues(exp, prices),
    )
    decay_artifacts = decay_result.write(snap)
    drift_result = analyze_portfolio_drift(
        StatefulPortfolioDriftEvidence(
            target_weights=target_weights,
            execution_snapshots=drift_execution_snapshots,
            actual_close_weights=drift_actual_weights,
            ledger=replay_ledger,
            trades=replay_trades,
            adapter_name=drift_adapter_name,
        ),
        policy=PortfolioDriftPolicy(**drift_cfg),
        run_id=run_card.run_id,
        validity_issues=alpha_bench_validity_issues(exp, prices),
    )
    drift_artifacts = drift_result.write(snap)
    artifacts = [
        journal,
        snap / "nav.csv",
        snap / "paper_ledger.csv",
        snap / "paper_trades.csv",
    ]
    if not target_weights.empty:
        artifacts.append(snap / "target_weights.csv")
    artifacts.extend(notes_artifacts)
    artifacts.extend(risk_artifacts)
    artifacts.extend(decay_artifacts)
    artifacts.extend(drift_artifacts)
    run_card.record_artifacts(*artifacts)
    notes_result.require_valid()
    risk_result.require_acceptable()
    decay_result.require_valid()
    drift_result.require_acceptable()

    min_weeks = int(exp.get("paper", {}).get("min_weeks", 8))
    n_runs = len(pd.read_csv(journal)) if journal.exists() else 1
    print(f"\n审计日志: {journal}（累计 {n_runs} 次运行）")
    print(f"资金守恒最大误差: {max_conservation_error:.12g}")
    print(f"Go-Live 建议: 连续运行 ≥ {min_weeks} 周后再考虑实盘")
    print(summary)


if __name__ == "__main__":
    main()
