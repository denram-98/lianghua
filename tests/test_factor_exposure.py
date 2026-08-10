"""因子暴露分析与去重：固定 OOS、精确身份和 shadow 决策。"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.research import (
    FactorExposurePolicy,
    FactorInstance,
    analyze_factor_exposures,
)
from research.pipeline import _common as research_common


def _instances() -> tuple[FactorInstance, ...]:
    return (
        FactorInstance(
            output_column="alpha",
            factor_ref="alpha@1.0.0",
            parameters_sha256="a" * 64,
        ),
        FactorInstance(
            output_column="beta",
            factor_ref="beta@1.0.0",
            parameters_sha256="b" * 64,
        ),
    )


def _policy(**overrides) -> FactorExposurePolicy:
    values = {
        "fixed_oos_start": "2024-01-01",
        "fixed_oos_end": "2024-01-12",
        "min_cross_section": 12,
        "min_pair_days": 8,
        "min_pair_coverage": 0.90,
        "max_abs_rank_correlation": 0.80,
        "min_incremental_ic": 0.01,
        "max_unknown_industry_ratio": 0.05,
    }
    values.update(overrides)
    return FactorExposurePolicy(**values)


def _frames(
    *,
    duplicate: bool = False,
    seed: int = 7,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=10)
    codes = [f"{index:06d}" for index in range(30)]
    signal_rows = []
    return_rows = []
    exposure_rows = []
    for date in dates:
        alpha = rng.normal(size=len(codes))
        beta = alpha.copy() if duplicate else rng.normal(size=len(codes))
        forward = 0.02 * alpha + 0.02 * beta + rng.normal(
            scale=0.003, size=len(codes)
        )
        for index, code in enumerate(codes):
            signal_rows.append(
                {
                    "date": date,
                    "code": code,
                    "alpha": alpha[index],
                    "beta": beta[index],
                }
            )
            return_rows.append(
                {
                    "date": date,
                    "code": code,
                    "forward_return": forward[index],
                }
            )
            exposure_rows.append(
                {
                    "date": date,
                    "code": code,
                    "industry": f"industry_{index % 3}",
                }
            )
    return (
        pd.DataFrame(signal_rows),
        pd.DataFrame(return_rows),
        pd.DataFrame(exposure_rows),
    )


def _analyze(
    signals: pd.DataFrame,
    returns: pd.DataFrame,
    exposures: pd.DataFrame,
    *,
    policy: FactorExposurePolicy | None = None,
    validity_issues: tuple[str, ...] = (),
):
    return analyze_factor_exposures(
        signals,
        returns,
        exposures,
        factor_instances=_instances(),
        policy=policy or _policy(),
        run_id="research-run",
        bench_policy_sha256="c" * 64,
        bench_report_sha256="d" * 64,
        validity_issues=validity_issues,
    )


def test_policy_and_factor_identity_fail_closed() -> None:
    with pytest.raises(ValueError, match="min_cross_section"):
        _policy(min_cross_section=2)
    with pytest.raises(ValueError, match="min_pair_coverage"):
        _policy(min_pair_coverage=1.1)
    with pytest.raises(ValueError, match="factor_ref"):
        FactorInstance(
            output_column="alpha",
            factor_ref="alpha",
            parameters_sha256="a" * 64,
        )
    with pytest.raises(ValueError, match="SHA-256"):
        FactorInstance(
            output_column="alpha",
            factor_ref="alpha@1.0.0",
            parameters_sha256="bad",
        )


def test_independent_factors_are_distinct_and_keep_exact_identity() -> None:
    signals, returns, exposures = _frames()

    result = _analyze(signals, returns, exposures)
    pair = result.pairs.iloc[0]

    assert result.overall_state == "reviewed"
    assert pair["classification"] == "distinct"
    assert pair["left_factor_ref"] == "alpha@1.0.0"
    assert pair["left_parameters_sha256"] == "a" * 64
    assert pair["right_factor_ref"] == "beta@1.0.0"
    assert pair["n_days"] == 10
    assert pair["pair_coverage"] == pytest.approx(1.0)


def test_exact_duplicate_is_a_shadow_redundancy_candidate() -> None:
    signals, returns, exposures = _frames(duplicate=True)

    result = _analyze(signals, returns, exposures)
    pair = result.pairs.iloc[0]

    assert pair["mean_abs_rank_correlation"] == pytest.approx(1.0)
    assert pair["left_incremental_ic_mean"] == pytest.approx(0.0)
    assert pair["right_incremental_ic_mean"] == pytest.approx(0.0)
    assert pair["classification"] == "redundant_candidate"
    assert pair["left_redundant_candidate"]
    assert pair["right_redundant_candidate"]
    assert not result.auto_modify_strategy


def test_low_matrix_coverage_is_insufficient_not_silently_shrunk() -> None:
    signals, returns, exposures = _frames()
    signals.loc[signals.index % 2 == 0, "beta"] = np.nan

    result = _analyze(signals, returns, exposures)
    pair = result.pairs.iloc[0]

    assert pair["pair_coverage"] == pytest.approx(0.5)
    assert pair["classification"] == "insufficient_data"
    assert "min_pair_coverage" in pair["gates_failed"]
    assert result.overall_state == "insufficient_data"


def test_invalid_integrity_evidence_overrides_but_preserves_counterfactual() -> None:
    signals, returns, exposures = _frames(duplicate=True)

    result = _analyze(
        signals,
        returns,
        exposures,
        validity_issues=("universe_membership_not_point_in_time",),
    )
    pair = result.pairs.iloc[0]

    assert result.overall_state == "invalid"
    assert pair["classification"] == "invalid"
    assert pair["counterfactual_classification"] == "redundant_candidate"
    assert result.validity_issues == (
        "universe_membership_not_point_in_time",
    )


def test_unknown_industry_breaches_contract_without_proxy_fallback() -> None:
    signals, returns, exposures = _frames()
    exposures.loc[exposures.index % 3 == 0, "industry"] = "UNKNOWN"

    result = _analyze(signals, returns, exposures)

    assert result.overall_state == "invalid"
    assert "industry_coverage_below_contract" in result.validity_issues
    assert (
        result.factors["unknown_industry_ratio"].min()
        > result.policy.max_unknown_industry_ratio
    )
    size = result.report()["style_exposures"]["size"]
    assert size["state"] == "unavailable"
    assert not size["proxy_used"]


def test_missing_columns_duplicates_and_alias_collisions_fail_closed() -> None:
    signals, returns, exposures = _frames()

    with pytest.raises(ValueError, match="缺少因子列"):
        _analyze(signals.drop(columns=["beta"]), returns, exposures)
    with pytest.raises(ValueError, match=r"重复 date\+code"):
        _analyze(
            pd.concat([signals, signals.iloc[[0]]], ignore_index=True),
            returns,
            exposures,
        )
    duplicate_alias = (
        _instances()[0],
        FactorInstance(
            output_column="alpha",
            factor_ref="beta@1.0.0",
            parameters_sha256="b" * 64,
        ),
    )
    with pytest.raises(ValueError, match="output_column"):
        analyze_factor_exposures(
            signals,
            returns,
            exposures,
            factor_instances=duplicate_alias,
            policy=_policy(),
            run_id="run",
            bench_policy_sha256="c" * 64,
            bench_report_sha256="d" * 64,
        )


def test_fixed_oos_ignores_later_data() -> None:
    signals, returns, exposures = _frames()
    first = _analyze(signals, returns, exposures)
    future_signals = signals.copy()
    future_signals["date"] += pd.Timedelta(days=366)
    future_signals[["alpha", "beta"]] = 999.0
    future_returns = returns.copy()
    future_returns["date"] += pd.Timedelta(days=366)
    future_returns["forward_return"] = -999.0
    future_exposures = exposures.copy()
    future_exposures["date"] += pd.Timedelta(days=366)

    second = _analyze(
        pd.concat([signals, future_signals], ignore_index=True),
        pd.concat([returns, future_returns], ignore_index=True),
        pd.concat([exposures, future_exposures], ignore_index=True),
    )

    pd.testing.assert_frame_equal(first.pairs, second.pairs)
    assert first.report() == second.report()


def test_artifacts_are_deterministic_atomic_and_source_backed(tmp_path) -> None:
    signals, returns, exposures = _frames()
    result = _analyze(signals, returns, exposures)

    first = result.report()
    second = result.report()
    paths = result.write(tmp_path)

    assert first == second
    assert len(first["report_sha256"]) == 64
    assert first["run_id"] == "research-run"
    assert first["bench_policy_sha256"] == "c" * 64
    assert first["bench_report_sha256"] == "d" * 64
    assert {path.name for path in paths} == {
        "factor_exposure_factors.csv",
        "factor_exposure_pairs.csv",
        "factor_exposure_daily_pairs.csv",
        "factor_exposure_industries.csv",
        "factor_exposure_report.json",
    }
    report_path = tmp_path / "factor_exposure_report.json"
    assert json.loads(report_path.read_text("utf-8")) == first


def test_project_policy_uses_alpha_bench_fixed_oos() -> None:
    experiment = research_common.load_experiment()
    bench_cfg = experiment["research"]["alpha_bench"]
    exposure_cfg = experiment["research"]["factor_exposure"]
    policy = FactorExposurePolicy(
        fixed_oos_start=bench_cfg["fixed_oos_start"],
        fixed_oos_end=bench_cfg["fixed_oos_end"],
        **exposure_cfg,
    )

    assert policy.fixed_oos_start == "2024-01-01"
    assert policy.fixed_oos_end == "2024-12-31"


def test_industry_metadata_requires_pit_adapter(monkeypatch) -> None:
    legacy = {
        "data": {"metadata": {"provider": "legacy"}}
    }
    monkeypatch.setattr(
        research_common,
        "alpha_bench_validity_issues",
        lambda experiment, prices: ("base_integrity_issue",),
    )

    issues = research_common.factor_exposure_validity_issues(
        legacy, pd.DataFrame()
    )

    assert issues == (
        "base_integrity_issue",
        "industry_metadata_not_point_in_time",
    )
    pit = {"data": {"metadata": {"provider": "point_in_time"}}}
    assert research_common.factor_exposure_validity_issues(
        pit, pd.DataFrame()
    ) == ("base_integrity_issue",)
    assert research_common.factor_exposure_validity_issues(
        legacy,
        pd.DataFrame(),
        require_industry_pit=False,
    ) == ("base_integrity_issue",)


def test_pair_only_review_never_emits_industry_claims() -> None:
    signals, returns, _ = _frames()

    result = analyze_factor_exposures(
        signals,
        returns,
        None,
        factor_instances=_instances(),
        policy=_policy(),
        run_id="run",
        bench_policy_sha256="c" * 64,
        bench_report_sha256="d" * 64,
        industry_review_mode="disabled",
    )

    assert result.overall_state == "reviewed"
    assert result.industry_review_mode == "disabled"
    assert result.industries.empty
    assert result.factors["industry_review_state"].eq(
        "disabled_for_pair_only_review"
    ).all()
    assert result.report()["industry_exposures"] == []


def test_single_factor_still_receives_industry_exposure_review() -> None:
    signals, returns, exposures = _frames()
    result = analyze_factor_exposures(
        signals,
        returns,
        exposures,
        factor_instances=(_instances()[0],),
        policy=_policy(),
        run_id="run",
        bench_policy_sha256="c" * 64,
        bench_report_sha256="d" * 64,
    )

    assert result.overall_state == "reviewed"
    assert result.pairs.empty
    assert not result.industries.empty


def test_single_factor_short_oos_is_insufficient() -> None:
    signals, returns, exposures = _frames()
    result = analyze_factor_exposures(
        signals,
        returns,
        exposures,
        factor_instances=(_instances()[0],),
        policy=_policy(min_pair_days=11),
        run_id="run",
        bench_policy_sha256="c" * 64,
        bench_report_sha256="d" * 64,
    )

    assert result.overall_state == "insufficient_data"
    assert result.factors.iloc[0]["state"] == "insufficient_data"
