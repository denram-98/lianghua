"""外部候选 Bench 的配置、假设与数据边界。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from quant.data.membership import write_membership_evidence
from quant.factors.external import load_external_factor_catalog
from quant.research import load_hypothesis_registry
from research.pipeline.run_candidate_bench import (
    candidate_evidence_gate_issues,
    candidate_forward_returns,
    load_candidate_membership,
    load_candidate_policy,
)

CATALOG_PATH = Path("research/config/external_factors.yaml")


def _daily_prices() -> pd.DataFrame:
    dates = pd.bdate_range("2024-01-02", periods=40)
    rows = []
    for number in range(4):
        for index, date in enumerate(dates):
            rows.append(
                {
                    "date": date,
                    "code": f"{number:06d}",
                    "close": 10.0 + number + index * 0.1,
                    "tradeable": True,
                }
            )
    return pd.DataFrame(rows)


def test_candidate_policy_and_hypotheses_bind_exact_instances() -> None:
    policy = load_candidate_policy(
        "research/config/candidate_factors.yaml"
    )
    catalog = load_external_factor_catalog(CATALOG_PATH)
    zoo = catalog.build_zoo()
    registry = load_hypothesis_registry(
        "research/config/external_hypotheses.yaml"
    )
    instances = {
        reference: zoo.parameter_hash(reference)
        for reference in zoo.factor_refs
    }

    registry.validate_factor_instances(zoo)
    registry.validate_protocol(
        fixed_oos_start=policy["alpha_bench"]["fixed_oos_start"]
    )
    registry.require_coverage(instances)
    snapshot = registry.snapshot()

    assert len(snapshot["hypotheses"]) == len(instances)
    assert {
        row["registration_mode"] for row in snapshot["hypotheses"]
    } == {"retrospective"}
    assert all(
        not factor.allowed_in_strategy for factor in catalog.factors
    )


def test_corr_rewire_hypothesis_is_active_and_exactly_bound() -> None:
    active = load_hypothesis_registry(
        "research/config/external_hypotheses.yaml"
    )
    definition = active.get("external_correlation_rewiring_stability@1.0.0")
    assert definition.registration_mode == "retrospective"
    assert definition.factor_bindings[0].factor_ref == (
        "external_vibe_corr_rewire_stability@1.0.0"
    )
    assert (
        definition.factor_bindings[0].parameters_sha256
        == "962c5bfffaf4c13be2d03d1890d8507ec98383dca8f728c6e0e6c885bbb27ac2"
    )


def test_candidate_forward_returns_use_only_future_labels() -> None:
    prices = _daily_prices()
    before = prices.copy(deep=True)

    result = candidate_forward_returns(prices, forward_days=5)

    expected_rows = prices["code"].nunique() * (
        prices["date"].nunique() - 5
    )
    assert len(result) == expected_rows
    first = result.sort_values(["code", "date"]).iloc[0]
    expected = (10.0 + 5 * 0.1) / 10.0 - 1.0
    assert first["forward_return"] == expected
    assert np.isfinite(result["forward_return"]).all()
    pd.testing.assert_frame_equal(prices, before)


def test_candidate_forward_returns_excludes_nontradeable_signal_rows() -> None:
    prices = _daily_prices()
    blocked_key = prices.loc[0, ["date", "code"]].to_dict()
    prices.loc[0, "tradeable"] = False

    result = candidate_forward_returns(prices, forward_days=5)

    blocked = result[
        result["date"].eq(blocked_key["date"])
        & result["code"].eq(blocked_key["code"])
    ]
    assert blocked.empty
    assert len(result) == 4 * 35 - 1

    with np.testing.assert_raises_regex(ValueError, "tradeable"):
        candidate_forward_returns(
            prices.drop(columns=["tradeable"]),
            forward_days=5,
        )


def test_candidate_forward_returns_never_bridges_membership_gap() -> None:
    prices = _daily_prices()
    code = "000000"
    dates = sorted(prices["date"].unique())
    missing_future = dates[5]
    prices = prices.loc[
        ~(prices["code"].eq(code) & prices["date"].eq(missing_future))
    ].reset_index(drop=True)

    result = candidate_forward_returns(prices, forward_days=5)

    bridged = result[
        result["code"].eq(code) & result["date"].eq(dates[0])
    ]
    assert bridged.empty


def test_candidate_membership_loader_requires_complete_pit_evidence(
    tmp_path: Path,
) -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03"])
    panel = pd.DataFrame(
        {
            "date": sessions,
            "code": ["000001", "000002"],
            "membership_source": ["fixture", "fixture"],
        }
    )
    panel_path, receipt_path = write_membership_evidence(
        tmp_path / "membership.parquet",
        panel=panel,
        universe="csi500",
        provider="fixture",
        endpoint="fixture.query(date)",
        expected_sessions=sessions,
        min_members_per_session=1,
        max_members_per_session=1,
    )
    experiment = {
        "data": {
            "universe": "csi500",
            "coverage": {
                "membership": {
                    "required": True,
                    "provider": "fixture",
                    "panel_path": str(panel_path),
                    "receipt_path": str(receipt_path),
                }
            },
        }
    }

    loaded = load_candidate_membership(experiment)

    pd.testing.assert_frame_equal(loaded, panel)
    experiment["data"]["coverage"]["membership"]["required"] = False
    with pytest.raises(ValueError, match="必须启用 PIT membership"):
        load_candidate_membership(experiment)


def test_candidate_final_gate_requires_reviewed_and_healthy_evidence() -> None:
    clean = candidate_evidence_gate_issues(
        exposure=SimpleNamespace(
            overall_state="reviewed",
            validity_issues=(),
        ),
        decay=SimpleNamespace(
            overall_state="complete",
            decay_state="healthy",
            validity_issues=(),
        ),
    )
    blocked = candidate_evidence_gate_issues(
        exposure=SimpleNamespace(
            overall_state="invalid",
            validity_issues=("static_industry",),
        ),
        decay=SimpleNamespace(
            overall_state="insufficient_data",
            decay_state="watch",
            validity_issues=("too_few_windows",),
        ),
    )

    assert clean == ()
    assert "factor_exposure_invalid" in blocked
    assert "factor_exposure:static_industry" in blocked
    assert "decay_monitor_insufficient_data" in blocked
    assert "decay_state_watch" in blocked


def test_candidate_final_gate_treats_zero_admission_as_normal_result() -> None:
    issues = candidate_evidence_gate_issues(
        exposure=SimpleNamespace(
            overall_state="reviewed",
            validity_issues=(),
        ),
        decay=SimpleNamespace(
            overall_state="invalid",
            decay_state="invalid",
            validity_issues=(
                "factor_baseline_not_admitted:candidate_rejected",
            ),
        ),
        admitted_outputs=(),
    )

    assert issues == ()


def test_candidate_final_gate_checks_only_admitted_decay_subset() -> None:
    decay = SimpleNamespace(
        overall_state="invalid",
        decay_state="invalid",
        validity_issues=(
            "factor_baseline_not_admitted:candidate_rejected",
        ),
        status=pd.DataFrame(
            [
                {
                    "subject_alias": "candidate_admitted",
                    "state": "healthy",
                    "issues": "",
                },
                {
                    "subject_alias": "candidate_rejected",
                    "state": "insufficient_data",
                    "issues": "not admitted",
                },
            ]
        ),
    )

    clean = candidate_evidence_gate_issues(
        exposure=SimpleNamespace(
            overall_state="reviewed",
            validity_issues=(),
        ),
        decay=decay,
        admitted_outputs=("candidate_admitted",),
    )
    missing = candidate_evidence_gate_issues(
        exposure=SimpleNamespace(
            overall_state="reviewed",
            validity_issues=(),
        ),
        decay=decay,
        admitted_outputs=("candidate_missing",),
    )

    assert clean == ()
    assert "decay_status_missing:candidate_missing" in missing
