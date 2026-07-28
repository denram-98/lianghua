from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.factors import FactorAdmissionRecord
from quant.research import FactorInstance
from quant.research.decay_monitor import (
    DecayMonitorPolicy,
    FactorDecayEvidence,
    StrategyDecayEvidence,
    monitor_decay,
)


FACTOR_HASH = "a" * 64
BENCH_HASH = "b" * 64
STRATEGY_HASH = "c" * 64
POLICY_HASH = "e" * 64


def _policy(**overrides) -> DecayMonitorPolicy:
    values = {
        "baseline_start": "2024-01-01",
        "baseline_end": "2024-01-06",
        "observation_window_days": 2,
        "min_baseline_days": 5,
        "min_observation_windows": 2,
        "min_window_coverage": 1.0,
        "warn_mean_ratio": 0.75,
        "decay_mean_ratio": 0.50,
        "warn_ir_ratio": 0.75,
        "decay_ir_ratio": 0.50,
        "warn_positive_rate_drop": 0.10,
        "decay_positive_rate_drop": 0.20,
        "min_consecutive_decay_windows": 2,
        "tolerance": 1e-10,
    }
    values.update(overrides)
    return DecayMonitorPolicy(**values)


def _factor_evidence(*, observation: str = "healthy") -> FactorDecayEvidence:
    baseline_dates = pd.date_range("2024-01-01", periods=6, freq="D")
    observation_dates = pd.date_range("2024-01-07", periods=6, freq="D")
    dates = baseline_dates.append(observation_dates)
    codes = [f"C{i}" for i in range(6)]
    signal_rows = []
    return_rows = []
    for date in dates:
        for index, code in enumerate(codes):
            signal_rows.append(
                {"date": date, "code": code, "factor_a": float(index)}
            )
            direction = (
                -1.0
                if observation == "decayed" and date in observation_dates
                else 1.0
            )
            return_rows.append(
                {
                    "date": date,
                    "code": code,
                    "forward_return": direction * float(index),
                }
            )
    summary = pd.DataFrame(
        [
            {
                "factor": "factor_a",
                "state": "admitted",
                "oos_start": "2024-01-01",
                "oos_end": "2024-01-06",
                "oos_days": 5,
                "oos_ic_mean": 1.0,
                "oos_ic_std": 0.0,
                "oos_ic_ir": 999.0,
            }
        ]
    )
    return FactorDecayEvidence(
        signals=pd.DataFrame(signal_rows),
        forward_returns=pd.DataFrame(return_rows),
        factor_instances=(
            FactorInstance(
                output_column="factor_a",
                factor_ref="factor_a@1.0.0",
                parameters_sha256=FACTOR_HASH,
            ),
        ),
        admission_records=(
            FactorAdmissionRecord(
                factor_ref="factor_a@1.0.0",
                output_column="factor_a",
                parameters_sha256=FACTOR_HASH,
                state="admitted",
                bench_run_id="bench-run-001",
                policy_sha256=POLICY_HASH,
                report_sha256=BENCH_HASH,
            ),
        ),
        bench_summary=summary,
        forward_days=1,
        min_cross_section=3,
    )


def _strategy_evidence(*, observation: str = "healthy"):
    baseline_dates = pd.date_range("2024-01-01", periods=6, freq="D")
    observation_dates = pd.date_range("2024-01-07", periods=4, freq="D")
    baseline = [0.02, 0.00, 0.02, 0.00, 0.02, 0.00]
    observed = (
        [-0.02, 0.00, -0.02, 0.00]
        if observation == "decayed"
        else [0.02, 0.00, 0.02, 0.00]
    )
    returns = pd.Series(
        [*baseline, *observed],
        index=baseline_dates.append(observation_dates),
        name="daily_return",
    )
    return StrategyDecayEvidence(
        daily_returns=returns,
        strategy_ref="multi_factor",
        strategy_sha256=STRATEGY_HASH,
    )


def _monitor(evidence, **overrides):
    values = {
        "evidence": evidence,
        "policy": _policy(),
        "run_id": "decay-run-001",
        "validity_issues": (),
    }
    values.update(overrides)
    return monitor_decay(**values)


def test_factor_adapter_validates_frozen_bench_and_reports_healthy() -> None:
    result = _monitor(_factor_evidence())

    assert result.evidence_type == "factor"
    assert result.overall_state == "complete"
    assert result.decay_state == "healthy"
    assert result.auto_modify_strategy is False
    assert result.auto_retire is False

    baseline = result.baselines.iloc[0]
    assert baseline["subject_ref"] == f"factor_a@1.0.0#{FACTOR_HASH}"
    assert baseline["n_days"] == 5
    assert baseline["mean"] == pytest.approx(1.0)
    assert baseline["source_report_sha256"] == BENCH_HASH
    assert len(result.windows) == 2
    assert result.windows["state"].eq("healthy").all()


def test_factor_two_independent_bad_windows_become_decay_candidate() -> None:
    result = _monitor(_factor_evidence(observation="decayed"))

    assert result.overall_state == "complete"
    assert result.decay_state == "decayed_candidate"
    assert result.status.iloc[0]["consecutive_decay_windows"] == 2
    assert result.windows["state"].eq("decayed").all()
    result.require_valid()


def test_decay_candidate_never_auto_retires_or_changes_strategy() -> None:
    result = _monitor(_factor_evidence(observation="decayed"))
    report = result.report()

    assert report["auto_retire"] is False
    assert report["auto_modify_strategy"] is False
    assert report["decay_state"] == "decayed_candidate"


def test_single_bad_latest_window_is_watch_not_decay_candidate() -> None:
    evidence = _factor_evidence()
    observation_dates = pd.date_range("2024-01-07", periods=6, freq="D")
    second_window_dates = observation_dates[3:5]
    mask = evidence.forward_returns["date"].isin(second_window_dates)
    evidence.forward_returns.loc[mask, "forward_return"] *= -1

    result = _monitor(evidence)

    assert result.decay_state == "watch"
    assert result.windows["state"].tolist() == ["healthy", "decayed"]


def test_factor_baseline_must_reconcile_exactly_to_alpha_bench() -> None:
    evidence = _factor_evidence()
    evidence.bench_summary.loc[0, "oos_ic_mean"] = 0.90

    result = _monitor(evidence)

    assert result.overall_state == "invalid"
    assert "bench_baseline_mean_mismatch:factor_a" in result.validity_issues
    with pytest.raises(ValueError, match="Decay Monitor 无效"):
        result.require_valid()


def test_non_admitted_factor_is_not_a_valid_decay_baseline() -> None:
    evidence = _factor_evidence()
    evidence.bench_summary.loc[0, "state"] = "rejected"

    result = _monitor(evidence)

    assert result.overall_state == "invalid"
    assert "factor_baseline_not_admitted:factor_a" in result.validity_issues


def test_observation_coverage_uses_authoritative_dates_without_inner_shrink() -> None:
    evidence = _factor_evidence()
    date = pd.Timestamp("2024-01-07")
    keep = ~(
        evidence.signals["date"].eq(date)
        & ~evidence.signals["code"].isin(["C0", "C1"])
    )
    evidence.signals = evidence.signals.loc[keep].copy()

    result = _monitor(evidence)

    assert result.overall_state == "invalid"
    assert "observation_window_coverage_below_contract:factor_a:1" in (
        result.validity_issues
    )
    daily = result.daily[
        (result.daily["subject_alias"] == "factor_a")
        & (result.daily["date"] == "2024-01-07")
    ].iloc[0]
    assert pd.isna(daily["metric_value"])


def test_factor_identity_change_changes_subject_and_report_hash() -> None:
    first = _monitor(_factor_evidence())
    evidence = _factor_evidence()
    evidence.factor_instances = (
        FactorInstance(
            output_column="factor_a",
            factor_ref="factor_a@1.0.1",
            parameters_sha256="d" * 64,
        ),
    )
    second = _monitor(evidence)

    assert first.status.iloc[0]["subject_ref"] != second.status.iloc[0][
        "subject_ref"
    ]
    assert first.report()["report_sha256"] != second.report()["report_sha256"]


def test_strategy_adapter_uses_same_fixed_baseline_and_post_oos_windows() -> None:
    result = _monitor(_strategy_evidence())

    assert result.evidence_type == "strategy"
    assert result.overall_state == "complete"
    assert result.decay_state == "healthy"
    assert result.baselines.iloc[0]["subject_ref"] == (
        f"multi_factor#{STRATEGY_HASH}"
    )
    assert result.windows["window_start"].min() > "2024-01-06"


def test_strategy_decay_requires_two_bad_windows() -> None:
    result = _monitor(_strategy_evidence(observation="decayed"))

    assert result.decay_state == "decayed_candidate"
    assert result.status.iloc[0]["consecutive_decay_windows"] == 2


def test_partial_tail_does_not_change_mature_window_classification() -> None:
    evidence = _strategy_evidence(observation="decayed")
    first = _monitor(evidence)
    evidence.daily_returns.loc[pd.Timestamp("2024-01-11")] = 100.0
    second = _monitor(evidence)

    pd.testing.assert_frame_equal(first.windows, second.windows)
    assert first.decay_state == second.decay_state


def test_not_enough_mature_windows_is_explicitly_insufficient() -> None:
    evidence = _strategy_evidence()
    evidence.daily_returns = evidence.daily_returns.iloc[:-2]

    result = _monitor(evidence)

    assert result.overall_state == "insufficient_data"
    assert result.decay_state == "insufficient_data"
    assert "min_observation_windows:multi_factor" in result.validity_issues
    result.require_valid()


def test_external_integrity_issue_invalidates_but_keeps_counterfactuals() -> None:
    result = _monitor(
        _strategy_evidence(),
        validity_issues=("coverage_contract_invalid",),
    )

    assert result.overall_state == "invalid"
    assert not result.windows.empty
    assert "coverage_contract_invalid" in result.validity_issues


@pytest.mark.parametrize(
    "mutation",
    ["duplicate_signal_key", "duplicate_return_date", "overlapping_identity"],
)
def test_structural_identity_contracts_fail_closed(mutation: str) -> None:
    if mutation == "duplicate_signal_key":
        evidence = _factor_evidence()
        evidence.signals = pd.concat(
            [evidence.signals, evidence.signals.iloc[[0]]],
            ignore_index=True,
        )
    elif mutation == "duplicate_return_date":
        evidence = _strategy_evidence()
        evidence.daily_returns.index = pd.DatetimeIndex(
            [
                *evidence.daily_returns.index[:-1],
                evidence.daily_returns.index[-2],
            ]
        )
    else:
        evidence = _factor_evidence()
        evidence.factor_instances = (
            evidence.factor_instances[0],
            evidence.factor_instances[0],
        )

    with pytest.raises(ValueError):
        _monitor(evidence)


def test_inputs_are_not_mutated() -> None:
    evidence = _factor_evidence()
    signals = evidence.signals.copy(deep=True)
    returns = evidence.forward_returns.copy(deep=True)
    summary = evidence.bench_summary.copy(deep=True)

    _monitor(evidence)

    pd.testing.assert_frame_equal(evidence.signals, signals)
    pd.testing.assert_frame_equal(evidence.forward_returns, returns)
    pd.testing.assert_frame_equal(evidence.bench_summary, summary)


def test_artifacts_are_deterministic_and_self_describing(tmp_path) -> None:
    first = _monitor(_factor_evidence(observation="decayed"))
    second = _monitor(_factor_evidence(observation="decayed"))

    assert first.report()["report_sha256"] == second.report()["report_sha256"]
    assert first.status["status_sha256"].tolist() == second.status[
        "status_sha256"
    ].tolist()

    artifacts = first.write(tmp_path)
    assert {path.name for path in artifacts} == {
        "decay_monitor_baselines.csv",
        "decay_monitor_windows.csv",
        "decay_monitor_daily.csv",
        "decay_monitor_status.csv",
        "decay_monitor_report.json",
        "decay_monitor.md",
    }
    report = json.loads(
        (tmp_path / "decay_monitor_report.json").read_text("utf-8")
    )
    assert report["schema_version"] == 1
    assert report["run_id"] == "decay-run-001"
    assert report["auto_retire"] is False
    assert len(report["artifact_records"]) == 5
