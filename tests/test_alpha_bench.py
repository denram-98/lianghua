"""严格 Alpha Bench：固定 OOS、随机对照、Walk-Forward 与状态门禁。"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

import research.pipeline._common as research_common
from quant.research.alpha_bench import (
    AlphaBenchAdmissionError,
    AlphaBenchPolicy,
    run_alpha_bench,
)


def _panel() -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(19)
    dates = pd.bdate_range("2020-01-02", "2026-06-30")
    codes = [f"{index:06d}" for index in range(30)]
    signal_rows: list[dict] = []
    return_rows: list[dict] = []
    for date in dates:
        values = rng.normal(size=len(codes))
        noise_factor = rng.normal(size=len(codes))
        returns = 0.02 * values + rng.normal(0, 0.003, size=len(codes))
        for code, value, noise, forward_return in zip(
            codes, values, noise_factor, returns
        ):
            signal_rows.append(
                {
                    "date": date,
                    "code": code,
                    "good": value,
                    "noise": noise,
                }
            )
            return_rows.append(
                {
                    "date": date,
                    "code": code,
                    "forward_return": forward_return,
                }
            )
    return pd.DataFrame(signal_rows), pd.DataFrame(return_rows)


def _policy(**overrides) -> AlphaBenchPolicy:
    values = {
        "fixed_oos_start": "2024-01-01",
        "fixed_oos_end": "2025-12-31",
        "forward_days": 5,
        "train_years": 1,
        "test_months": 6,
        "step_months": 6,
        "random_trials": 99,
        "min_cross_section": 20,
        "min_oos_days": 300,
        "min_oos_ic_mean": 0.05,
        "min_oos_ic_ir": 0.50,
        "max_random_p_value": 0.05,
        "min_walk_forward_folds": 3,
        "min_positive_fold_ratio": 0.80,
        "min_median_fold_ic": 0.05,
    }
    values.update(overrides)
    return AlphaBenchPolicy(**values)


def test_strong_factor_is_admitted_and_random_control_is_reproducible() -> None:
    signals, forward = _panel()
    policy = _policy()

    first = run_alpha_bench(
        signals,
        forward,
        factor_columns=["good"],
        policy=policy,
        random_seed=17,
    )
    second = run_alpha_bench(
        signals,
        forward,
        factor_columns=["good"],
        policy=policy,
        random_seed=17,
    )

    row = first.summary.set_index("factor").loc["good"]
    assert row["state"] == "admitted"
    assert bool(row["admitted"])
    assert row["oos_start"] == "2024-01-01"
    assert row["oos_end"] == "2025-12-31"
    assert row["oos_days"] >= policy.min_oos_days
    assert row["random_p_value_adjusted"] <= policy.max_random_p_value
    pd.testing.assert_frame_equal(first.summary, second.summary)
    pd.testing.assert_frame_equal(first.random_controls, second.random_controls)


def test_noise_and_missing_factors_are_rejected_or_insufficient() -> None:
    signals, forward = _panel()
    result = run_alpha_bench(
        signals,
        forward,
        factor_columns=["noise", "missing"],
        policy=_policy(),
        random_seed=23,
    )
    states = result.summary.set_index("factor")["state"].to_dict()

    assert states["noise"] == "rejected"
    assert states["missing"] == "insufficient_data"
    with pytest.raises(AlphaBenchAdmissionError, match="noise, missing"):
        result.require_admission()


def test_signal_coverage_cannot_silently_shrink_oos_universe() -> None:
    signals, forward = _panel()
    oos = signals["date"].between("2024-01-01", "2025-12-31")
    missing_codes = signals["code"].astype(int) < 12
    signals.loc[oos & missing_codes, "good"] = np.nan

    result = run_alpha_bench(
        signals,
        forward,
        factor_columns=["good"],
        policy=_policy(min_signal_label_ratio=0.90),
        random_seed=29,
    )
    row = result.summary.iloc[0]

    assert row["signal_label_coverage"] == pytest.approx(0.60)
    assert row["state"] == "insufficient_data"
    assert "min_signal_label_ratio" in row["gates_failed"]


def test_fixed_oos_ignores_data_after_frozen_end() -> None:
    signals, forward = _panel()
    changed = forward.copy()
    changed.loc[changed["date"] > "2025-12-31", "forward_return"] *= -100
    policy = _policy()

    baseline = run_alpha_bench(
        signals,
        forward,
        factor_columns=["good"],
        policy=policy,
        random_seed=31,
    )
    modified = run_alpha_bench(
        signals,
        changed,
        factor_columns=["good"],
        policy=policy,
        random_seed=31,
    )

    pd.testing.assert_frame_equal(baseline.summary, modified.summary)
    pd.testing.assert_frame_equal(baseline.folds, modified.folds)
    pd.testing.assert_frame_equal(
        baseline.random_controls, modified.random_controls
    )


def test_walk_forward_instability_blocks_oos_signal() -> None:
    signals, forward = _panel()
    unstable = forward.copy()
    development = unstable["date"] < "2024-01-01"
    alternating_year = unstable["date"].dt.year.mod(2).eq(1)
    unstable.loc[development & alternating_year, "forward_return"] *= -1

    result = run_alpha_bench(
        signals,
        unstable,
        factor_columns=["good"],
        policy=_policy(),
        random_seed=41,
    )
    row = result.summary.iloc[0]

    assert row["oos_ic_mean"] > 0.05
    assert row["state"] == "rejected"
    assert row["positive_fold_ratio"] < 0.80


def test_result_writes_machine_readable_artifacts(tmp_path) -> None:
    signals, forward = _panel()
    result = run_alpha_bench(
        signals,
        forward,
        factor_columns=["good"],
        policy=_policy(),
        random_seed=47,
    )

    artifacts = result.write(tmp_path)

    assert {path.name for path in artifacts} == {
        "alpha_bench_summary.csv",
        "alpha_bench_folds.csv",
        "alpha_bench_random_controls.csv",
        "alpha_bench_report.json",
    }
    report = json.loads((tmp_path / "alpha_bench_report.json").read_text("utf-8"))
    assert report["schema_version"] == 1
    assert report["all_admitted"] is True
    assert report["policy"]["fixed_oos_start"] == "2024-01-01"


def test_integrity_issue_invalidates_statistically_strong_factor(tmp_path) -> None:
    signals, forward = _panel()
    result = run_alpha_bench(
        signals,
        forward,
        factor_columns=["good"],
        policy=_policy(),
        random_seed=53,
        validity_issues=["universe_membership_not_point_in_time"],
    )

    row = result.summary.iloc[0]
    assert row["oos_ic_mean"] > 0.05
    assert row["state"] == "invalid"
    assert not bool(row["admitted"])
    assert "integrity:universe_membership_not_point_in_time" in row[
        "gates_failed"
    ]
    result.write(tmp_path)
    report = json.loads((tmp_path / "alpha_bench_report.json").read_text("utf-8"))
    assert report["validity_issues"] == [
        "universe_membership_not_point_in_time"
    ]


def test_validity_adapter_detects_static_membership_and_financial_pit(
    tmp_path, monkeypatch
) -> None:
    manifest = tmp_path / "data" / "prices.coverage.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "expected_codes": ["000001"],
                "requested_start": "2024-01-01",
                "requested_end": "2024-12-31",
                "membership_mode": "static_snapshot",
            }
        ),
        encoding="utf-8",
    )
    experiment = {
        "data": {
            "coverage": {
                "enabled": True,
                "manifest_path": "data/prices.coverage.json",
            },
            "financial": {"announcement_lag_days": 1},
        },
        "strategy": {"factor_weights": {"value": 0.2}},
    }
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-04-10"]),
            "financial_ann_date": pd.to_datetime(["2024-04-10"]),
        }
    )
    monkeypatch.setattr(research_common, "REPO_ROOT", tmp_path)

    issues = research_common.alpha_bench_validity_issues(experiment, prices)

    assert issues == (
        "universe_membership_not_point_in_time",
        "financial_pit_temporal_violation",
    )


def test_policy_rejects_moving_or_overlapping_oos_contract() -> None:
    with pytest.raises(ValueError, match="fixed_oos"):
        AlphaBenchPolicy(fixed_oos_start="", fixed_oos_end="2025-12-31")
    with pytest.raises(ValueError, match="早于"):
        AlphaBenchPolicy(
            fixed_oos_start="2025-01-01",
            fixed_oos_end="2024-01-01",
        )
    with pytest.raises(ValueError, match="step_months"):
        _policy(test_months=6, step_months=3)
