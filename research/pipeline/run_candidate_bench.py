"""外部候选因子：校验、预筛、Alpha Bench 与重复性审查。

该入口与正式 `research` 流水线隔离。候选未准入是正常研究结论，不等于
流水线失败；只有数据、校验或证据链损坏才失败。它永不修改 Strategy
Specification。

运行：
    python research/pipeline/run_candidate_bench.py
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

try:
    from ._common import (
        REPO_ROOT,
        RESEARCH_ROOT,
        alpha_bench_validity_issues,
        build_tradable_universe,
        factor_exposure_validity_issues,
        load_candidate_membership,
        load_experiment,
        load_prices,
        validate_strategy_data,
    )
except ImportError:
    from _common import (
        REPO_ROOT,
        RESEARCH_ROOT,
        alpha_bench_validity_issues,
        build_tradable_universe,
        factor_exposure_validity_issues,
        load_candidate_membership,
        load_experiment,
        load_prices,
        validate_strategy_data,
    )

from quant.data.resample import require_daily_prices
from quant.data import (
    apply_point_in_time_membership,
)
from quant.factors import file_sha256, policy_sha256
from quant.factors.external import (
    PIT_MEMBERSHIP_COLUMN,
    attach_pit_membership_context,
    load_external_factor_catalog,
)
from quant.factors.external.screening import (
    CandidateScreenPolicy,
    screen_external_candidates,
)
from quant.factors.external.validation import (
    validate_external_candidates,
    write_external_candidate_validation,
)
from quant.research import (
    AlphaBenchPolicy,
    DecayMonitorPolicy,
    FactorDecayEvidence,
    FactorExposurePolicy,
    FactorInstance,
    ResearchRunCard,
    analyze_factor_exposures,
    load_hypothesis_registry,
    monitor_decay,
    run_alpha_bench,
)

CANDIDATE_POLICY_SCHEMA_VERSION = 1


def candidate_evidence_gate_issues(
    *,
    exposure: Any,
    decay: Any,
    admitted_outputs: tuple[str, ...] | None = None,
) -> tuple[str, ...]:
    """汇总已准入子集的重复性与衰退阻断项；None 保留全局审查。"""
    issues: list[str] = []
    if admitted_outputs == ():
        return ()
    if exposure.overall_state != "reviewed":
        issues.append(f"factor_exposure_{exposure.overall_state}")
    issues.extend(
        f"factor_exposure:{issue}"
        for issue in exposure.validity_issues
    )
    if admitted_outputs is None:
        if decay.overall_state != "complete":
            issues.append(f"decay_monitor_{decay.overall_state}")
        if decay.decay_state != "healthy":
            issues.append(f"decay_state_{decay.decay_state}")
        issues.extend(
            f"decay_monitor:{issue}" for issue in decay.validity_issues
        )
    else:
        admitted = set(admitted_outputs)
        status = decay.status
        selected = status.loc[status["subject_alias"].isin(admitted)]
        present = set(selected["subject_alias"].astype(str))
        for missing in sorted(admitted - present):
            issues.append(f"decay_status_missing:{missing}")
        for row in selected.itertuples(index=False):
            if str(row.state) != "healthy":
                issues.append(
                    f"decay_state_{row.state}:{row.subject_alias}"
                )
            raw_issues = str(getattr(row, "issues", "")).strip()
            if raw_issues:
                issues.append(
                    f"decay_monitor:{row.subject_alias}:{raw_issues}"
                )
        factor_specific = {
            "factor_baseline_not_admitted",
            "non_positive_baseline_mean",
        }
        for issue in decay.validity_issues:
            prefix, separator, subject = str(issue).partition(":")
            if separator and prefix in factor_specific and subject not in admitted:
                continue
            issues.append(f"decay_monitor:{issue}")
    return tuple(dict.fromkeys(issues))


def load_candidate_policy(path: str | Path) -> dict[str, Any]:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("candidate policy 必须是 YAML mapping")
    if payload.get("schema_version") != CANDIDATE_POLICY_SCHEMA_VERSION:
        raise ValueError("不支持的 candidate policy schema_version")
    required = {
        "trust",
        "screening",
        "alpha_bench",
        "factor_exposure",
        "decay_monitor",
    }
    missing = sorted(required - set(payload))
    extra = sorted(
        set(payload) - required - {"schema_version"}
    )
    if missing:
        raise ValueError("candidate policy 缺少: " + ", ".join(missing))
    if extra:
        raise ValueError(
            "candidate policy 包含未知字段: " + ", ".join(extra)
        )
    return payload


def candidate_forward_returns(
    prices: pd.DataFrame,
    *,
    forward_days: int,
) -> pd.DataFrame:
    if int(forward_days) <= 0:
        raise ValueError("forward_days 必须为正整数")
    require_daily_prices(prices, context="候选因子前瞻收益")
    required = {"date", "code", "close", "tradeable"}
    missing = sorted(required - set(prices.columns))
    if missing:
        raise ValueError(
            "候选因子前瞻收益缺少列: " + ", ".join(missing)
        )
    if not pd.api.types.is_bool_dtype(prices["tradeable"]):
        raise ValueError("候选因子前瞻收益 tradeable 必须是布尔列")
    frame = prices[["date", "code", "close", "tradeable"]].copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="raise").dt.normalize()
    if frame.duplicated(["date", "code"]).any():
        raise ValueError("候选因子前瞻收益存在重复 date+code")
    sessions = pd.DatetimeIndex(frame["date"].unique()).sort_values()
    horizon = int(forward_days)
    future_by_date = {
        sessions[index]: sessions[index + horizon]
        for index in range(max(0, len(sessions) - horizon))
    }
    frame["future_date"] = frame["date"].map(future_by_date)
    future_prices = frame[["date", "code", "close"]].rename(
        columns={"date": "future_date", "close": "future_close"}
    )
    labeled = frame.merge(
        future_prices,
        on=["future_date", "code"],
        how="left",
        validate="many_to_one",
    )
    labeled["forward_return"] = (
        labeled["future_close"] / labeled["close"] - 1.0
    )
    eligible = labeled["tradeable"].fillna(False)
    return labeled.loc[
        eligible & labeled["forward_return"].notna(),
        ["date", "code", "forward_return"],
    ].sort_values(["date", "code"]).reset_index(drop=True)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="执行隔离的外部候选筛选与 Alpha Bench",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--policy",
        type=Path,
        default=RESEARCH_ROOT / "config" / "candidate_factors.yaml",
    )
    parser.add_argument(
        "--hypotheses",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_hypotheses.yaml",
    )
    parser.add_argument(
        "--factor-ref",
        action="append",
        dest="factor_refs",
        help="只评测指定版本化候选；可重复使用",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "bench",
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    candidate_policy = load_candidate_policy(args.policy)
    experiment = load_experiment()
    catalog = load_external_factor_catalog(args.catalog)
    selected = catalog.selected(
        catalog.computable_factor_refs
        if args.factor_refs is None
        else args.factor_refs
    )
    selected_refs = [factor.factor_ref for factor in selected]
    output = args.output_dir

    run_config = {
        "candidate_policy": candidate_policy,
        "selected_factor_refs": selected_refs,
        "catalog_snapshot": catalog.snapshot(),
        "research_data": experiment.get("data", {}),
        "candidate_data_mode": {
            "rolling_context": "historical_membership_union_full_history",
            "evaluation_filter": "same_day_point_in_time_membership",
            "cross_sectional_context": "same_day_point_in_time_membership",
            "pit_context_column": PIT_MEMBERSHIP_COLUMN,
        },
        "formal_strategy_modified": False,
        "auto_promote": False,
    }
    config_paths = [
        args.catalog,
        args.policy,
        args.hypotheses,
        RESEARCH_ROOT / "config" / "experiment.yaml",
        REPO_ROOT / "config" / "strategy.yaml",
    ]
    seed = int(candidate_policy["trust"]["random_seed"])

    with ResearchRunCard(
        run_type="candidate_bench",
        output_dir=output,
        repo_root=REPO_ROOT,
        config=run_config,
        config_paths=config_paths,
        random_seed=seed,
        include_packages=True,
    ) as run_card:
        print("[1/7] 加载研究日线并执行纯量价数据门禁 ...")
        calculation_prices = build_tradable_universe(
            load_prices(
                require_pit_membership=False,
                attach_financials=False,
            )
        )
        membership = load_candidate_membership(experiment)
        calculation_prices, context_report = attach_pit_membership_context(
            calculation_prices,
            membership,
            strict=True,
        )
        prices = apply_point_in_time_membership(
            calculation_prices,
            membership,
        )
        require_daily_prices(prices, context="外部候选因子")
        validate_strategy_data(prices, require_financials=False)
        run_card.record_dataframe(
            "candidate_calculation_prices",
            calculation_prices,
        )
        run_card.record_dataframe("candidate_prices", prices)

        print("[2/7] 本地适配、确定性与时间安全校验 ...")
        validation, inventory, values = validate_external_candidates(
            calculation_prices,
            catalog,
            factor_refs=selected_refs,
            eligible_pairs=membership,
            calculation_context=context_report,
        )
        validation_paths = write_external_candidate_validation(
            output / "validation",
            report=validation,
            inventory=inventory,
            values=values,
        )
        run_card.record_dataframe("candidate_values", values)
        run_card.record_artifacts(*validation_paths)
        if validation["status"] != "validated":
            raise RuntimeError(
                "候选本地校验失败: "
                + "; ".join(validation["issues"])
            )

        print("[3/7] 执行无收益标签候选预筛 ...")
        screen_policy = CandidateScreenPolicy(
            **candidate_policy["screening"]
        )
        screen = screen_external_candidates(
            values,
            factor_metadata=inventory,
            policy=screen_policy,
            catalog_hash=catalog.snapshot()["catalog_hash"],
            validation_evidence_hash=validation["evidence_hash"],
        )
        screen_paths = screen.write(output / "screening")
        run_card.record_artifacts(*screen_paths)
        screened = set(screen.screened_factor_columns)
        expected = set(inventory["output_column"].astype(str))
        if screened != expected:
            failed = screen.factors.loc[
                ~screen.factors["state"].eq("screened_in"),
                "factor_ref",
            ].astype(str)
            raise RuntimeError(
                "候选预筛未通过: " + ", ".join(failed)
            )

        print("[4/7] 校验候选假设并执行严格 Alpha Bench ...")
        zoo = catalog.build_zoo(selected_refs)
        instances = {
            factor.factor_ref: zoo.parameter_hash(factor.factor_ref)
            for factor in selected
        }
        hypotheses = load_hypothesis_registry(args.hypotheses)
        hypotheses.validate_factor_instances(zoo)
        bench_policy = AlphaBenchPolicy(
            **candidate_policy["alpha_bench"]
        )
        hypotheses.validate_protocol(
            fixed_oos_start=bench_policy.fixed_oos_start
        )
        hypotheses.require_coverage(instances)
        outputs = tuple(
            factor.output_column for factor in selected
        )
        forward = candidate_forward_returns(
            prices,
            forward_days=bench_policy.forward_days,
        )
        run_card.record_dataframe("candidate_forward_returns", forward)
        bench = run_alpha_bench(
            values,
            forward,
            factor_columns=outputs,
            policy=bench_policy,
            random_seed=seed,
            validity_issues=alpha_bench_validity_issues(
                experiment,
                prices,
                factor_outputs=outputs,
            ),
        )
        bench_paths = bench.write(output / "alpha_bench")
        run_card.record_artifacts(*bench_paths)
        bench_report = output / "alpha_bench" / "alpha_bench_report.json"
        bench_policy_hash = policy_sha256(bench_policy.to_dict())
        bench_report_hash = file_sha256(bench_report)

        admissions = zoo.admission_records(
            bench.summary,
            bench_run_id=run_card.run_id,
            policy_sha256=bench_policy_hash,
            report_sha256=bench_report_hash,
        )
        zoo_path = zoo.write_snapshot(
            output / "candidate_alpha_zoo_snapshot.json",
            admissions=admissions,
        )
        hypothesis_snapshot = hypotheses.snapshot_from_bench(
            summary=bench.summary,
            factor_bindings={
                factor.output_column: factor.factor_ref
                for factor in selected
            },
            factor_parameter_hashes=instances,
            run_id=run_card.run_id,
            fixed_oos_start=bench_policy.fixed_oos_start,
            fixed_oos_end=bench_policy.fixed_oos_end,
            policy_sha256=bench_policy_hash,
            report_sha256=bench_report_hash,
        )
        hypothesis_path = hypotheses.write_snapshot(
            output / "candidate_hypothesis_snapshot.json",
            snapshot=hypothesis_snapshot,
        )
        run_card.record_artifacts(zoo_path, hypothesis_path)

        print("[5/7] 执行固定OOS因子间重复性审查（不作行业声明） ...")
        exposure_policy = FactorExposurePolicy(
            fixed_oos_start=bench_policy.fixed_oos_start,
            fixed_oos_end=bench_policy.fixed_oos_end,
            **candidate_policy["factor_exposure"],
        )
        factor_instances = tuple(
            FactorInstance(
                output_column=factor.output_column,
                factor_ref=factor.factor_ref,
                parameters_sha256=instances[factor.factor_ref],
            )
            for factor in selected
        )
        exposure = analyze_factor_exposures(
            values,
            forward,
            None,
            factor_instances=factor_instances,
            policy=exposure_policy,
            run_id=run_card.run_id,
            bench_policy_sha256=bench_policy_hash,
            bench_report_sha256=bench_report_hash,
            validity_issues=factor_exposure_validity_issues(
                experiment,
                prices,
                factor_outputs=outputs,
                require_industry_pit=False,
            ),
            industry_review_mode="disabled",
        )
        exposure_paths = exposure.write(output / "factor_exposure")
        run_card.record_artifacts(*exposure_paths)

        print("[6/7] 建立仅限已准入实例的衰退基线 ...")
        decay_policy = DecayMonitorPolicy(
            baseline_start=bench_policy.fixed_oos_start,
            baseline_end=bench_policy.fixed_oos_end,
            **candidate_policy["decay_monitor"],
        )
        decay = monitor_decay(
            evidence=FactorDecayEvidence(
                signals=values,
                forward_returns=forward,
                factor_instances=factor_instances,
                admission_records=tuple(admissions),
                bench_summary=bench.summary,
                forward_days=bench_policy.forward_days,
                min_cross_section=bench_policy.min_cross_section,
            ),
            policy=decay_policy,
            run_id=run_card.run_id,
            validity_issues=alpha_bench_validity_issues(
                experiment,
                prices,
                factor_outputs=outputs,
            ),
        )
        decay_paths = decay.write(output / "decay_monitor")
        run_card.record_artifacts(*decay_paths)

        print("[7/7] 冻结证据并执行候选准入门禁 ...")
        admitted_outputs = tuple(
            bench.summary.loc[
                bench.summary["state"].eq("admitted"), "factor"
            ].astype(str)
        )
        evidence_issues = candidate_evidence_gate_issues(
            exposure=exposure,
            decay=decay,
            admitted_outputs=admitted_outputs,
        )
        if evidence_issues:
            raise RuntimeError(
                "候选重复性/衰退证据未通过: "
                + "; ".join(evidence_issues)
            )
        rejected = len(bench.summary) - len(admitted_outputs)
        print(
            f"候选评估完成：准入 {len(admitted_outputs)} 个，"
            f"未准入 {rejected} 个。所有因子仍保持 candidate；"
            "正式晋升必须由用户明确决定。"
        )


if __name__ == "__main__":
    main()
