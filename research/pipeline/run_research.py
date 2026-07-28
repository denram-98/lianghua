"""因子研究编排：IC、分组收益、研究报告。

运行：python research/pipeline/run_research.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd

try:
    from ._common import (
        trusted_research_run,
        RESEARCH_ROOT,
        alpha_bench_validity_issues,
        factor_exposure_validity_issues,
        build_tradable_universe,
        ensure_report_dir,
        load_experiment,
        load_prices,
        make_strategy,
        normalize_signals,
        validate_strategy_data,
    )
except ImportError:  # 兼容 python research/pipeline/run_research.py
    from _common import (
        trusted_research_run,
        RESEARCH_ROOT,
        alpha_bench_validity_issues,
        factor_exposure_validity_issues,
        build_tradable_universe,
        ensure_report_dir,
        load_experiment,
        load_prices,
        make_strategy,
        normalize_signals,
        validate_strategy_data,
    )

from quant.data.resample import require_daily_prices
from quant.factors import (
    build_default_alpha_zoo,
    file_sha256,
    policy_sha256,
)
from quant.features.signal_generation import generate_strategy_scores
from quant.research import (
    AlphaBenchPolicy,
    DecayMonitorPolicy,
    FactorDecayEvidence,
    FactorExposurePolicy,
    FactorInstance,
    analyze_factor_exposures,
    load_hypothesis_registry,
    monitor_decay,
    run_alpha_bench,
)


def forward_returns(prices: pd.DataFrame, days: int) -> pd.DataFrame:
    if days <= 0:
        raise ValueError("forward days 必须为正整数")
    require_daily_prices(prices, context="前瞻收益")
    df = prices.sort_values(["code", "date"]).copy()
    future_close = df.groupby("code", sort=False)["close"].shift(-days)
    df["forward_return"] = future_close / df["close"] - 1.0
    return df[["date", "code", "forward_return"]].dropna()


def quantile_portfolio_returns(
    signals: pd.DataFrame,
    fwd: pd.DataFrame,
    *,
    n_quantiles: int = 5,
    score_col: str = "score",
) -> pd.DataFrame:
    merged = signals.merge(fwd, on=["date", "code"], how="inner")
    rows = []
    for dt, g in merged.groupby("date"):
        g = g.dropna(subset=[score_col, "forward_return"])
        if len(g) < n_quantiles * 5:
            continue
        g = g.copy()
        g["quantile"] = pd.qcut(g[score_col], n_quantiles, labels=False, duplicates="drop")
        for q, sub in g.groupby("quantile"):
            rows.append(
                {
                    "date": dt,
                    "quantile": int(q) + 1,
                    "mean_return": sub["forward_return"].mean(),
                }
            )
    daily = pd.DataFrame(rows)
    if daily.empty:
        return daily
    pivot = daily.pivot(index="date", columns="quantile", values="mean_return")
    return pivot.cumsum().add(1.0)


@trusted_research_run("research")
def main(*, run_card) -> None:
    exp = load_experiment()
    r_cfg = exp.get("research", {})
    p_cfg = exp.get("portfolio", {})
    n_q = int(r_cfg.get("n_quantiles", 5))
    fwd_days = int(r_cfg.get("forward_days", 5))
    bench_cfg = r_cfg.get("alpha_bench")
    if not isinstance(bench_cfg, dict):
        raise RuntimeError("正式因子研究必须配置 research.alpha_bench")
    policy = AlphaBenchPolicy(forward_days=fwd_days, **bench_cfg)
    decay_cfg = r_cfg.get("decay_monitor")
    if not isinstance(decay_cfg, dict):
        raise RuntimeError(
            "正式因子研究必须配置 research.decay_monitor"
        )
    decay_policy = DecayMonitorPolicy(
        baseline_start=policy.fixed_oos_start,
        baseline_end=policy.fixed_oos_end,
        **decay_cfg,
    )
    exposure_cfg = r_cfg.get("factor_exposure")
    if not isinstance(exposure_cfg, dict):
        raise RuntimeError(
            "正式因子研究必须配置 research.factor_exposure"
        )
    exposure_policy = FactorExposurePolicy(
        fixed_oos_start=policy.fixed_oos_start,
        fixed_oos_end=policy.fixed_oos_end,
        **exposure_cfg,
    )
    strategy_cfg = exp.get("strategy", {})
    formal_factor_outputs = [
        str(name)
        for name, weight in strategy_cfg.get("factor_weights", {}).items()
        if float(weight) > 0
    ]
    financial_cfg = strategy_cfg.get("financial_factor", {})
    zoo = build_default_alpha_zoo(
        value_financial_weights=strategy_cfg.get(
            "value_financial_weights"
        ),
        financial_fallback_to_proxy=bool(
            financial_cfg.get("fallback_to_proxy", False)
        ),
        financial_min_metrics_per_stock=int(
            financial_cfg.get("min_metrics_per_stock", 3)
        ),
    )
    unregistered = sorted(
        set(formal_factor_outputs) - set(zoo.output_columns)
    )
    if unregistered:
        raise RuntimeError(
            "正式因子尚未注册 Alpha Zoo: " + ", ".join(unregistered)
        )
    formal_bindings = {
        output: zoo.ref_for_output(output)
        for output in formal_factor_outputs
    }
    formal_factor_instances = {
        reference: zoo.parameter_hash(reference)
        for reference in formal_bindings.values()
    }
    exposure_instances = tuple(
        FactorInstance(
            output_column=output,
            factor_ref=reference,
            parameters_sha256=formal_factor_instances[reference],
        )
        for output, reference in formal_bindings.items()
    )
    hypothesis_registry = load_hypothesis_registry(
        RESEARCH_ROOT / "config" / "hypotheses.yaml"
    )
    hypothesis_registry.validate_factor_instances(zoo)
    hypothesis_registry.validate_protocol(
        fixed_oos_start=policy.fixed_oos_start
    )
    hypothesis_registry.require_coverage(formal_factor_instances)
    formal_factors = [*formal_factor_outputs, "score"]
    name = strategy_cfg.get("name", "strategy")
    out = ensure_report_dir("research", name)

    print("[1/5] 加载并清洗数据 ...")
    prices = load_prices()
    run_card.record_dataframe("prices", prices)
    run_card.record_artifacts(
        ensure_report_dir("data_quality") / "latest_coverage.json"
    )
    require_daily_prices(prices, context="因子研究")
    validate_strategy_data(prices)
    prices = build_tradable_universe(prices)
    print(
        f"      {prices['date'].min()} ~ {prices['date'].max()}, "
        f"{prices['code'].nunique()} 只股票"
    )

    print("[2/5] 生成策略信号 ...")
    strat = make_strategy()
    signals = normalize_signals(
        generate_strategy_scores(
            strat, prices, portfolio_cfg=p_cfg, profile="research"
        )
    )

    print("[3/5] 执行严格 Alpha Bench ...")
    fwd = forward_returns(prices, fwd_days)
    run_card.record_dataframe("signals", signals)
    run_card.record_dataframe("forward_returns", fwd)
    bench = run_alpha_bench(
        signals,
        fwd,
        factor_columns=formal_factors,
        policy=policy,
        random_seed=int(exp.get("trust", {}).get("random_seed", 20260726)),
        validity_issues=alpha_bench_validity_issues(exp, prices),
    )
    bench_artifacts = bench.write(out)
    bench_report = out / "alpha_bench_report.json"
    bench_policy_sha256 = policy_sha256(policy.to_dict())
    bench_report_sha256 = file_sha256(bench_report)
    admissions = zoo.admission_records(
        bench.summary[
            bench.summary["factor"].isin(formal_factor_outputs)
        ],
        bench_run_id=run_card.run_id,
        policy_sha256=bench_policy_sha256,
        report_sha256=bench_report_sha256,
        factor_bindings=formal_bindings,
    )
    zoo_snapshot = zoo.snapshot(admissions=admissions)
    zoo_artifact = zoo.write_snapshot(
        out / "alpha_zoo_snapshot.json",
        admissions=admissions,
    )
    bench_artifacts.append(zoo_artifact)
    hypothesis_snapshot = hypothesis_registry.snapshot_from_bench(
        summary=bench.summary,
        factor_bindings=formal_bindings,
        factor_parameter_hashes=formal_factor_instances,
        run_id=run_card.run_id,
        fixed_oos_start=policy.fixed_oos_start,
        fixed_oos_end=policy.fixed_oos_end,
        policy_sha256=bench_policy_sha256,
        report_sha256=bench_report_sha256,
    )
    hypothesis_artifact = hypothesis_registry.write_snapshot(
        out / "hypothesis_registry_snapshot.json",
        snapshot=hypothesis_snapshot,
    )
    bench_artifacts.append(hypothesis_artifact)
    exposure_review = analyze_factor_exposures(
        signals,
        fwd,
        prices[["date", "code", "industry"]],
        factor_instances=exposure_instances,
        policy=exposure_policy,
        run_id=run_card.run_id,
        bench_policy_sha256=bench_policy_sha256,
        bench_report_sha256=bench_report_sha256,
        validity_issues=factor_exposure_validity_issues(exp, prices),
    )
    exposure_report = exposure_review.report()
    exposure_artifacts = exposure_review.write(out)
    bench_artifacts.extend(exposure_artifacts)
    decay_result = monitor_decay(
        FactorDecayEvidence(
            signals=signals,
            forward_returns=fwd,
            factor_instances=exposure_instances,
            admission_records=tuple(admissions),
            bench_summary=bench.summary,
            forward_days=policy.forward_days,
            min_cross_section=policy.min_cross_section,
        ),
        policy=decay_policy,
        run_id=run_card.run_id,
        validity_issues=alpha_bench_validity_issues(exp, prices),
    )
    decay_report = decay_result.report()
    bench_artifacts.extend(decay_result.write(out))

    print("[4/5] 计算描述性 IC 与分组收益 ...")
    from quant.metrics import compute_ic
    factor_df = signals[["date", "code", "score"]].rename(columns={"score": "factor"})
    ic_series = compute_ic(
        factor_df,
        fwd,
        factor_col="factor",
        return_col="forward_return",
    )
    ic_summary = pd.Series(
        {
            "ic_mean": ic_series.mean(),
            "ic_std": ic_series.std(),
            "ic_ir": ic_series.mean() / ic_series.std() if ic_series.std() else 0.0,
            "n_days": int(ic_series.notna().sum()),
        },
        name=strat.__class__.__name__,
    )
    q_nav = quantile_portfolio_returns(signals, fwd, n_quantiles=n_q)

    print("[5/5] 写入报告并执行准入门禁 ...")
    ic_series.to_csv(out / "ic_series.csv", header=True)
    ic_summary.to_csv(out / "ic_summary.csv", header=True)
    if not q_nav.empty:
        q_nav.to_csv(out / "quantile_returns.csv")

    factor_states = ", ".join(
        f"{row.factor}={row.state}" for row in bench.summary.itertuples()
    )
    validity_text = (
        ", ".join(bench.validity_issues)
        if bench.validity_issues
        else "无"
    )
    hypothesis_states = ", ".join(
        f"{row['hypothesis_ref']}={row['outcome']}"
        for row in hypothesis_snapshot["hypotheses"]
    )
    exposure_pair_states = ", ".join(
        f"{row.left_output_column}/{row.right_output_column}={row.classification}"
        for row in exposure_review.pairs.itertuples()
    )
    lines = [
        f"# 研究报告: {name}",
        "",
        "## Alpha Bench 正式准入",
        "",
        f"- 全部准入: {bench.all_admitted}",
        f"- 固定 OOS: {policy.fixed_oos_start} 至 {policy.fixed_oos_end}",
        f"- 随机对照次数: {policy.random_trials}",
        f"- Alpha Zoo hash: {zoo_snapshot['zoo_hash']}",
        (
            "- Hypothesis Registry hash: "
            f"{hypothesis_snapshot['registry_sha256']}"
        ),
        f"- 假设状态: {hypothesis_states}",
        f"- 因子状态: {factor_states}",
        f"- Factor Exposure Review 状态: {exposure_review.overall_state}",
        f"- Decay Monitor 状态: {decay_result.decay_state}",
        f"- Decay Monitor hash: {decay_report['report_sha256']}",
        f"- Factor Exposure Review hash: {exposure_report['report_sha256']}",
        f"- 因子对去重分类: {exposure_pair_states}",
        "- 自动修改 Strategy Specification: 否",
        f"- 有效性问题: {validity_text}",
        "",
        "## 全样本描述性 IC（不作为准入依据）",
        "",
        f"- IC 均值: {ic_summary['ic_mean']:.4f}",
        f"- IC 标准差: {ic_summary['ic_std']:.4f}",
        f"- IC IR: {ic_summary['ic_ir']:.4f}",
        f"- 有效交易日: {int(ic_summary['n_days'])}",
        "",
        "## 配置",
        "",
        f"- 信号模式: {p_cfg.get('rebalance_mode', 'full')}",
        f"- 前瞻收益天数: {fwd_days}",
        f"- 分组数: {n_q}",
        f"- 配置文件: `{RESEARCH_ROOT / 'config'}`",
        "",
    ]
    (out / "research_report.md").write_text("\n".join(lines), encoding="utf-8")
    artifacts = [
        out / "ic_series.csv",
        out / "ic_summary.csv",
        out / "research_report.md",
        *bench_artifacts,
    ]
    quantile_path = out / "quantile_returns.csv"
    if not q_nav.empty:
        artifacts.append(quantile_path)
    run_card.record_artifacts(*artifacts)
    print(f"\n研究产出: {out}")
    decay_result.require_valid()
    bench.require_admission()
    print(ic_summary)


if __name__ == "__main__":
    main()
