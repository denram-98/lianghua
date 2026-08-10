"""回测编排：信号 → 权重 → 回测 → 绩效报告。

运行：python research/pipeline/run_backtest.py
"""
from __future__ import annotations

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


@trusted_research_run("backtest")
def main(*, run_card) -> None:
    from quant.backtest import BacktestEngine
    from quant.metrics import performance_summary, write_report
    from quant.paper import replay_hold_review_strategy
    from quant.research import (
        DecayMonitorPolicy,
        PortfolioDriftPolicy,
        RiskXRayPolicy,
        StatefulPortfolioDriftEvidence,
        StrategyDecayEvidence,
        VectorPortfolioDriftEvidence,
        analyze_portfolio_drift,
        analyze_risk_xray,
        build_rebalance_notes,
        monitor_decay,
    )

    exp = load_experiment()
    bt_cfg = exp.get("backtest", {})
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
            "正式回测必须配置 research.alpha_bench、"
            "research.decay_monitor 和 research.portfolio_drift"
        )
    decay_policy = DecayMonitorPolicy(
        baseline_start=bench_cfg["fixed_oos_start"],
        baseline_end=bench_cfg["fixed_oos_end"],
        **decay_cfg,
    )

    print("[1/4] 加载数据 ...")
    prices = load_prices()
    run_card.record_dataframe("prices", prices)
    run_card.record_artifacts(
        ensure_report_dir("data_quality") / "latest_coverage.json"
    )
    validate_strategy_data(prices)
    prices = build_tradable_universe(prices)

    print("[2/4] 生成信号与目标权重 ...")
    strat = make_strategy()
    signals = generate_strategy_scores(
        strat, prices, portfolio_cfg=p_cfg, profile="research"
    )
    mode = str(p_cfg.get("rebalance_mode", "full")).lower()
    stateful_replay = None
    print("[3/4] 运行回测 ...")
    if mode == "hold_review":
        stateful_replay = replay_hold_review_strategy(
            prices,
            signals,
            make_cost_model(stress=False),
            n_holdings=n_hold,
            hold_buffer=int(p_cfg.get("hold_buffer", 0)),
            factor_weights=s_cfg.get("factor_weights"),
            initial_cash=float(bt_cfg.get("initial_cash", 1.0)),
        )
        result = stateful_replay.result
        target_weights = stateful_replay.target_weights
        print(
            f"      有状态持仓审查日数: "
            f"{result.metadata.get('n_target_reviews', 0)}"
        )
    else:
        target_weights = build_target_weights(
            prices, signals, strategy_cfg=s_cfg, portfolio_cfg=p_cfg
        )
        print(f"      调仓日数: {target_weights['date'].nunique()}")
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
            "rebalance_mode": mode,
            "config": str(exp),
        },
    )
    if stateful_replay is not None:
        stateful_replay.ledger.to_csv(out / "execution_ledger.csv", index=False)
        if not target_weights.empty:
            target_weights.to_csv(out / "target_weights_history.csv", index=False)
    notes_result = build_rebalance_notes(
        target_weights,
        result.trades,
        stateful_replay.ledger if stateful_replay is not None else pd.DataFrame(),
        run_id=run_card.run_id,
        rebalance_mode=mode,
        n_holdings=n_hold,
        hold_buffer=int(p_cfg.get("hold_buffer", 0)),
    )
    notes_artifacts = notes_result.write(out)
    risk_cfg = exp.get("research", {}).get("risk_xray")
    if not isinstance(risk_cfg, dict):
        raise RuntimeError("正式回测必须配置 research.risk_xray")
    risk_result = analyze_risk_xray(
        result.weights,
        result.daily_returns,
        prices,
        turnover=result.turnover,
        cost=result.cost,
        ledger=(
            stateful_replay.ledger if stateful_replay is not None else None
        ),
        trades=result.trades,
        limits=make_risk_limits(),
        policy=RiskXRayPolicy(**risk_cfg),
        run_id=run_card.run_id,
        validity_issues=factor_exposure_validity_issues(exp, prices),
    )
    risk_artifacts = risk_result.write(out)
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
    decay_artifacts = decay_result.write(out)
    if stateful_replay is not None:
        drift_evidence = StatefulPortfolioDriftEvidence(
            target_weights=target_weights,
            execution_snapshots=stateful_replay.execution_snapshots,
            actual_close_weights=result.weights,
            ledger=stateful_replay.ledger,
            trades=result.trades,
            adapter_name="stateful_hold_review",
        )
    else:
        drift_evidence = VectorPortfolioDriftEvidence(
            target_weights=target_weights,
            actual_close_weights=result.weights,
            adapter_name="vector_backtest",
        )
    drift_result = analyze_portfolio_drift(
        drift_evidence,
        policy=PortfolioDriftPolicy(**drift_cfg),
        run_id=run_card.run_id,
        validity_issues=alpha_bench_validity_issues(exp, prices),
    )
    drift_artifacts = drift_result.write(out)
    artifacts = [
        out / "summary.csv",
        out / "nav.csv",
        out / "turnover.csv",
        out / "report.md",
    ]
    if not result.trades.empty:
        artifacts.append(out / "trades.csv")
    if stateful_replay is not None:
        artifacts.append(out / "execution_ledger.csv")
        if not target_weights.empty:
            artifacts.append(out / "target_weights_history.csv")
    artifacts.extend(notes_artifacts)
    artifacts.extend(risk_artifacts)
    artifacts.extend(decay_artifacts)
    artifacts.extend(drift_artifacts)
    run_card.record_artifacts(*artifacts)
    notes_result.require_valid()
    risk_result.require_acceptable()
    decay_result.require_valid()
    drift_result.require_acceptable()
    print(f"\n报告目录: {out}")


if __name__ == "__main__":
    main()
