from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.backtest import CostModel
from quant.paper import (
    PortfolioState,
    apply_daily_rebalance_detailed,
    replay_hold_review_strategy,
    replay_paper_portfolio,
)
from quant.research.portfolio_drift import (
    PortfolioDriftPolicy,
    StatefulPortfolioDriftEvidence,
    VectorPortfolioDriftEvidence,
    analyze_portfolio_drift,
)


def _prices() -> pd.DataFrame:
    rows = []
    for date, open_a, close_a in (
        ("2024-01-02", 10.0, 10.0),
        ("2024-01-03", 10.0, 10.2),
        ("2024-01-04", 10.2, 10.1),
        ("2024-01-05", 10.1, 10.3),
    ):
        rows.extend(
            [
                {
                    "date": pd.Timestamp(date),
                    "code": "A",
                    "open": open_a,
                    "close": close_a,
                    "is_suspended": False,
                    "is_st": False,
                    "tradeable": True,
                    "industry": "I1",
                },
                {
                    "date": pd.Timestamp(date),
                    "code": "B",
                    "open": 20.0,
                    "close": 20.0,
                    "is_suspended": False,
                    "is_st": False,
                    "tradeable": True,
                    "industry": "I2",
                },
            ]
        )
    return pd.DataFrame(rows)


def _policy(**overrides) -> PortfolioDriftPolicy:
    values = {
        "max_target_to_executable_l1": 0.10,
        "max_executable_to_actual_l1": 0.10,
        "max_total_l1": 0.10,
        "max_name_abs_drift": 0.10,
        "max_unexplained_residual": 1e-8,
        "tolerance": 1e-8,
    }
    values.update(overrides)
    return PortfolioDriftPolicy(**values)


def _snapshots(
    *,
    theoretical_a: float = 0.5,
    theoretical_b: float = 0.5,
    executable_a: float = 0.5,
    executable_b: float = 0.5,
) -> pd.DataFrame:
    rows = []
    for code, theoretical, executable in (
        ("A", theoretical_a, executable_a),
        ("B", theoretical_b, executable_b),
    ):
        rows.append(
            {
                "signal_date": "2024-01-02",
                "execute_date": "2024-01-03",
                "code": code,
                "risk_approved_weight": theoretical,
                "normalized_target_weight": (
                    theoretical / (theoretical_a + theoretical_b)
                    if theoretical_a + theoretical_b
                    else 0.0
                ),
                "capacity_adjusted_target_weight": executable,
                "pretrade_current_weight": 0.0,
                "executable_weight": executable,
                "postcost_open_actual_weight": executable,
                "is_blocked": False,
                "block_reason": "",
                "is_deferred": False,
                "open_verified": True,
                "valuation_price": 10.0 if code == "A" else 20.0,
            }
        )
    return pd.DataFrame(rows)


def _targets(a: float = 0.5, b: float = 0.5) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "signal_date": ["2024-01-02", "2024-01-02"],
            "date": ["2024-01-03", "2024-01-03"],
            "code": ["A", "B"],
            "weight": [a, b],
        }
    )


def _actual(a: float = 0.5, b: float = 0.5) -> pd.DataFrame:
    return pd.DataFrame(
        {"A": [a], "B": [b]},
        index=pd.DatetimeIndex(["2024-01-03"], name="date"),
    )


def _ledger(a: float = 0.5, b: float = 0.5) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": ["2024-01-03"],
            "cash": [max(0.0, 1.0 - a - b)],
            "holdings_value": [a + b],
            "nav": [1.0],
            "n_holdings": [int(a > 0) + int(b > 0)],
            "blocked_orders": [0],
            "trade_cost": [0.0],
            "turnover": [a + b],
            "stale_price_holdings": [0],
            "conservation_error": [0.0],
        }
    )


def _stateful(
    *,
    targets: pd.DataFrame | None = None,
    snapshots: pd.DataFrame | None = None,
    actual: pd.DataFrame | None = None,
    ledger: pd.DataFrame | None = None,
) -> StatefulPortfolioDriftEvidence:
    return StatefulPortfolioDriftEvidence(
        target_weights=_targets() if targets is None else targets,
        execution_snapshots=_snapshots() if snapshots is None else snapshots,
        actual_close_weights=_actual() if actual is None else actual,
        ledger=_ledger() if ledger is None else ledger,
        trades=pd.DataFrame(),
        adapter_name="stateful_hold_review",
    )


def test_execution_seam_exposes_exact_normalisation_without_changing_fill() -> None:
    prices = _prices()
    target = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-03")],
            "signal_date": [pd.Timestamp("2024-01-02")],
            "code": ["A"],
            "weight": [0.10],
        }
    )
    detailed = apply_daily_rebalance_detailed(
        PortfolioState(nav=1.0, cash=1.0, initial_nav=1.0),
        prices[prices["date"].isin(pd.to_datetime(["2024-01-02", "2024-01-03"]))],
        target,
        CostModel(),
    )

    row = detailed.execution_snapshots.set_index("code").loc["A"]
    assert row["risk_approved_weight"] == pytest.approx(0.10)
    assert row["normalized_target_weight"] == pytest.approx(1.0)
    assert row["executable_weight"] == pytest.approx(1.0)
    assert detailed.state.holdings["A"] > 0


def test_replays_expose_same_source_execution_snapshots_and_actual_weights() -> None:
    prices = _prices()
    signals = prices[["date", "code"]].copy()
    signals["score"] = signals["code"].map({"A": 2.0, "B": 1.0})

    hold_review = replay_hold_review_strategy(
        prices,
        signals,
        CostModel(),
        n_holdings=1,
        initial_cash=1.0,
    )
    full = replay_paper_portfolio(
        prices,
        pd.DataFrame(
            {
                "date": [pd.Timestamp("2024-01-02")],
                "code": ["A"],
                "weight": [0.10],
            }
        ),
        CostModel(),
        initial_cash=1.0,
    )

    assert not hold_review.execution_snapshots.empty
    assert not full.execution_snapshots.empty
    assert not full.weights.empty
    assert set(full.execution_snapshots["execute_date"]) <= set(
        pd.to_datetime(full.weights.index).strftime("%Y-%m-%d")
    )


def test_aligned_three_layer_evidence_is_complete() -> None:
    result = analyze_portfolio_drift(
        _stateful(),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert result.overall_state == "complete"
    assert result.drift_state == "aligned"
    assert result.auto_modify_strategy is False
    assert result.auto_modify_execution is False
    assert result.events.iloc[0]["total_l1"] == pytest.approx(0.0)
    assert "__CASH__" in set(result.positions["code"])


def test_risk_budget_normalisation_is_visible_and_material() -> None:
    targets = _targets(0.10, 0.0).iloc[[0]].copy()
    snapshots = _snapshots(
        theoretical_a=0.10,
        theoretical_b=0.0,
        executable_a=1.0,
        executable_b=0.0,
    ).iloc[[0]].copy()
    result = analyze_portfolio_drift(
        _stateful(
            targets=targets,
            snapshots=snapshots,
            actual=_actual(1.0, 0.0),
            ledger=_ledger(1.0, 0.0),
        ),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert result.overall_state == "complete"
    assert result.drift_state == "material_drift"
    assert result.events.iloc[0]["target_to_executable_l1"] == pytest.approx(0.90)
    assert "RISK_BUDGET_OVERRIDE" in set(result.attribution["attribution_code"])
    with pytest.raises(ValueError, match="组合偏差超过"):
        result.require_acceptable()


def test_open_to_close_market_move_is_separate_from_execution_gap() -> None:
    result = analyze_portfolio_drift(
        _stateful(
            actual=_actual(0.55, 0.45),
            ledger=_ledger(0.55, 0.45),
        ),
        policy=_policy(max_executable_to_actual_l1=0.04),
        run_id="drift-run-001",
    )

    event = result.events.iloc[0]
    assert event["target_to_executable_l1"] == pytest.approx(0.0)
    assert event["executable_to_actual_l1"] == pytest.approx(0.05)
    assert result.drift_state == "material_drift"
    assert "OPEN_TO_CLOSE_PRICE_DRIFT" in set(
        result.attribution["attribution_code"]
    )


def test_union_alignment_does_not_drop_unexpected_actual_position() -> None:
    actual = _actual()
    actual["C"] = 0.10
    actual["A"] = 0.40
    result = analyze_portfolio_drift(
        _stateful(actual=actual, ledger=_ledger(0.5, 0.5)),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert "C" in set(result.positions["code"])
    assert result.overall_state == "invalid"
    assert "actual_position_missing_execution_snapshot:2024-01-03:C" in (
        result.validity_issues
    )


def test_target_snapshot_identity_mismatch_is_invalid() -> None:
    snapshots = _snapshots()
    snapshots.loc[snapshots["code"] == "A", "risk_approved_weight"] = 0.40
    result = analyze_portfolio_drift(
        _stateful(snapshots=snapshots),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert result.overall_state == "invalid"
    assert "target_snapshot_weight_mismatch:2024-01-02:A" in result.validity_issues


def test_duplicate_event_code_fails_closed() -> None:
    snapshots = pd.concat([_snapshots(), _snapshots().iloc[[0]]])
    with pytest.raises(ValueError, match="execute_date\\+code"):
        analyze_portfolio_drift(
            _stateful(snapshots=snapshots),
            policy=_policy(),
            run_id="drift-run-001",
        )


def test_vector_adapter_is_explicitly_insufficient_not_fabricated() -> None:
    result = analyze_portfolio_drift(
        VectorPortfolioDriftEvidence(
            target_weights=_targets(),
            actual_close_weights=_actual(),
            adapter_name="vector_backtest",
        ),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert result.overall_state == "insufficient_data"
    assert result.drift_state == "insufficient_data"
    assert "executable_plan_unavailable:vector_backtest" in result.validity_issues
    result.require_acceptable()


def test_blocked_snapshot_requires_reason_and_zero_fill() -> None:
    snapshots = _snapshots()
    snapshots.loc[0, "is_blocked"] = True
    snapshots.loc[0, "block_reason"] = ""
    result = analyze_portfolio_drift(
        _stateful(snapshots=snapshots),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert result.overall_state == "invalid"
    assert "blocked_reason_missing:2024-01-03:A" in result.validity_issues


def test_full_paper_tail_signal_without_execution_is_not_false_invalid() -> None:
    prices = _prices()
    targets = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-05")],
            "code": ["A", "A"],
            "weight": [0.10, 0.10],
        }
    )
    replay = replay_paper_portfolio(
        prices,
        targets,
        CostModel(),
        initial_cash=1.0,
    )
    result = analyze_portfolio_drift(
        StatefulPortfolioDriftEvidence(
            target_weights=targets,
            execution_snapshots=replay.execution_snapshots,
            actual_close_weights=replay.weights,
            ledger=replay.ledger,
            trades=replay.trades,
            adapter_name="full_paper_replay",
        ),
        policy=_policy(),
        run_id="drift-run-001",
    )

    assert result.overall_state == "complete"
    assert not any(
        issue.startswith("target_missing_execution_snapshot:2024-01-05")
        for issue in result.validity_issues
    )

def test_inputs_are_not_mutated() -> None:
    evidence = _stateful()
    originals = [
        evidence.target_weights.copy(deep=True),
        evidence.execution_snapshots.copy(deep=True),
        evidence.actual_close_weights.copy(deep=True),
        evidence.ledger.copy(deep=True),
    ]
    analyze_portfolio_drift(
        evidence,
        policy=_policy(),
        run_id="drift-run-001",
    )
    for actual, expected in zip(
        [
            evidence.target_weights,
            evidence.execution_snapshots,
            evidence.actual_close_weights,
            evidence.ledger,
        ],
        originals,
    ):
        pd.testing.assert_frame_equal(actual, expected)


def test_artifacts_are_deterministic_and_self_describing(tmp_path) -> None:
    first = analyze_portfolio_drift(
        _stateful(),
        policy=_policy(),
        run_id="drift-run-001",
    )
    second = analyze_portfolio_drift(
        _stateful(),
        policy=_policy(),
        run_id="drift-run-001",
    )
    assert first.report()["report_sha256"] == second.report()["report_sha256"]

    artifacts = first.write(tmp_path)
    assert {path.name for path in artifacts} == {
        "portfolio_drift_positions.csv",
        "portfolio_drift_events.csv",
        "portfolio_drift_attribution.csv",
        "portfolio_drift_report.json",
        "portfolio_drift.md",
    }
    report = json.loads(
        (tmp_path / "portfolio_drift_report.json").read_text("utf-8")
    )
    assert report["schema_version"] == 1
    assert report["run_id"] == "drift-run-001"
    assert report["auto_modify_strategy"] is False
    assert report["auto_modify_execution"] is False
    assert len(report["artifact_records"]) == 3
