from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.research.rebalance_notes import build_rebalance_notes


def _targets() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "signal_date": "2024-01-02",
                "date": "2024-01-03",
                "code": "A",
                "score": 2.0,
                "rank": 1,
                "was_held": False,
                "reason": "新买入",
                "weight": 0.5,
            },
            {
                "signal_date": "2024-01-02",
                "date": "2024-01-03",
                "code": "B",
                "score": 1.0,
                "rank": 2,
                "was_held": True,
                "reason": "继续持有",
                "weight": 0.5,
            },
        ]
    )


def _trades() -> pd.DataFrame:
    common = {
        "signal_date": "2024-01-02",
        "execute_date": "2024-01-03",
        "price_source": "local_daily",
        "open_verified": True,
        "portfolio_turnover": 0.5,
    }
    return pd.DataFrame(
        [
            {
                **common,
                "code": "A",
                "side": "buy",
                "shares": 50.0,
                "requested_shares": 50.0,
                "amount": 500.0,
                "requested_amount": 500.0,
                "cost": 1.0,
                "status": "filled",
                "block_reason": "",
            },
            {
                **common,
                "code": "C",
                "side": "sell",
                "shares": 0.0,
                "requested_shares": 20.0,
                "amount": 0.0,
                "requested_amount": 200.0,
                "cost": 0.0,
                "status": "blocked",
                "block_reason": "limit_down",
            },
        ]
    )


def _ledger() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": "2024-01-03",
                "cash": 499.0,
                "holdings_value": 500.0,
                "nav": 999.0,
                "trade_cost": 1.0,
                "turnover": 0.5,
                "blocked_orders": 1,
                "conservation_error": 0.0,
            }
        ]
    )


def _build(**overrides):
    arguments = {
        "target_weights": _targets(),
        "trades": _trades(),
        "ledger": _ledger(),
        "run_id": "run-001",
        "rebalance_mode": "hold_review",
        "n_holdings": 2,
        "hold_buffer": 1,
    }
    arguments.update(overrides)
    return build_rebalance_notes(**arguments)


def test_detailed_notes_close_decision_execution_and_exit() -> None:
    result = _build()

    assert result.overall_state == "complete"
    assert result.auto_modify_strategy is False
    notes = result.notes.set_index("code")
    assert notes.loc["A", "decision_code"] == "ENTER_TOP_N"
    assert notes.loc["A", "execution_code"] == "FILLED"
    assert notes.loc["B", "decision_code"] == "RETAIN_TOP_N"
    assert notes.loc["B", "execution_code"] == "NO_CHANGE"
    assert notes.loc["C", "decision_code"] == "EXIT_NOT_SELECTED"
    assert notes.loc["C", "execution_code"] == "BLOCKED_LIMIT_DOWN"
    assert notes["note_id"].is_unique

    event = result.events.iloc[0]
    assert event["state"] == "complete"
    assert event["n_notes"] == 3
    assert event["n_blocked"] == 1
    assert event["event_sha256"]


def test_hold_buffer_reason_is_stable_code() -> None:
    targets = _targets()
    targets.loc[targets["code"] == "B", "rank"] = 3

    result = _build(target_weights=targets)

    note = result.notes.set_index("code").loc["B"]
    assert note["decision_code"] == "RETAIN_BUFFER"


@pytest.mark.parametrize(
    ("block_reason", "execution_code"),
    [
        ("limit_up", "BLOCKED_LIMIT_UP"),
        ("limit_down", "BLOCKED_LIMIT_DOWN"),
        ("suspended_or_restricted", "BLOCKED_SUSPENDED_OR_RESTRICTED"),
        ("data_error", "BLOCKED_DATA_ERROR"),
        ("source_conflict", "BLOCKED_SOURCE_CONFLICT"),
        ("vendor_unknown", "BLOCKED_OTHER"),
    ],
)
def test_block_reason_mapping(block_reason: str, execution_code: str) -> None:
    trades = _trades()
    trades.loc[trades["code"] == "C", "block_reason"] = block_reason

    result = _build(trades=trades)

    assert (
        result.notes.set_index("code").loc["C", "execution_code"]
        == execution_code
    )


def test_detailed_evidence_fails_closed_on_unreconciled_new_target() -> None:
    trades = _trades().query("code != 'A'").copy()
    trades.loc[:, "status"] = "filled"
    trades.loc[:, "block_reason"] = ""
    ledger = _ledger()
    ledger.loc[:, "blocked_orders"] = 0
    result = _build(trades=trades, ledger=ledger)

    assert result.overall_state == "invalid"
    assert "target_without_execution:A" in result.validity_issues
    with pytest.raises(ValueError, match="Rebalance Notes 无效"):
        result.require_valid()


def test_new_target_deferred_when_blocked_exit_consumes_capacity() -> None:
    ledger = _ledger()
    ledger.loc[:, "trade_cost"] = 0.0
    result = _build(
        trades=_trades().query("code != 'A'").copy(), ledger=ledger
    )
    note = result.notes.set_index("code").loc["A"]

    assert note["execution_code"] == "DEFERRED_CAPACITY"
    assert note["reconciliation_state"] == "complete"
    assert result.overall_state == "complete"


def test_blocked_trade_without_reason_is_invalid() -> None:
    trades = _trades()
    trades.loc[trades["code"] == "C", "block_reason"] = ""

    result = _build(trades=trades)

    assert result.overall_state == "invalid"
    assert "blocked_trade_missing_reason:C" in result.validity_issues


def test_ledger_mismatch_is_invalid() -> None:
    ledger = _ledger()
    ledger.loc[0, "trade_cost"] = 2.0

    result = _build(ledger=ledger)

    assert result.overall_state == "invalid"
    assert "ledger_trade_cost_mismatch:2024-01-03" in result.validity_issues


def test_full_detailed_no_change_uses_ledger_for_t_plus_one() -> None:
    targets = _targets().iloc[[1]].drop(columns=["signal_date"]).copy()
    targets["date"] = "2024-01-02"
    empty_detailed = _trades().iloc[0:0].copy()
    ledger = pd.concat(
        [
            pd.DataFrame(
                [
                    {
                        "date": "2024-01-02",
                        "cash": 500.0,
                        "holdings_value": 500.0,
                        "nav": 1000.0,
                        "trade_cost": 0.0,
                        "turnover": 0.0,
                        "blocked_orders": 0,
                        "conservation_error": 0.0,
                    }
                ]
            ),
            _ledger().assign(trade_cost=0.0, turnover=0.0, blocked_orders=0),
        ],
        ignore_index=True,
    )

    result = _build(
        target_weights=targets,
        trades=empty_detailed,
        ledger=ledger,
        rebalance_mode="full",
    )

    note = result.notes.iloc[0]
    assert note["execute_date"] == "2024-01-03"
    assert note["execution_code"] == "NO_CHANGE"
    assert result.overall_state == "complete"

def test_aggregate_backtest_adapter_is_explicitly_insufficient() -> None:
    targets = _targets().drop(columns=["signal_date"]).copy()
    targets["date"] = "2024-01-02"
    aggregate = pd.DataFrame(
        [
            {
                "signal_date": "2024-01-02",
                "execute_date": "2024-01-03",
                "turnover": 0.5,
                "cost": 0.001,
                "n_holdings": 2,
                "blocked_count": 0,
            }
        ]
    )

    result = _build(
        target_weights=targets,
        trades=aggregate,
        ledger=pd.DataFrame(),
        rebalance_mode="full",
    )

    assert result.overall_state == "insufficient_data"
    assert result.events.iloc[0]["evidence_level"] == "aggregate"
    assert result.notes["execution_code"].eq("UNOBSERVED").all()
    result.require_valid()


def test_artifacts_are_deterministic_and_self_describing(tmp_path) -> None:
    first = _build()
    second = _build()

    assert first.notes["note_id"].tolist() == second.notes["note_id"].tolist()
    assert first.events["event_sha256"].tolist() == second.events[
        "event_sha256"
    ].tolist()
    artifacts = first.write(tmp_path)

    assert {path.name for path in artifacts} == {
        "rebalance_notes.csv",
        "rebalance_events.csv",
        "rebalance_notes_report.json",
        "rebalance_notes.md",
    }
    report = json.loads((tmp_path / "rebalance_notes_report.json").read_text("utf-8"))
    assert report["schema_version"] == 1
    assert report["run_id"] == "run-001"
    assert report["auto_modify_strategy"] is False
    assert len(report["artifact_records"]) == 3


def test_duplicate_target_identity_is_rejected() -> None:
    targets = pd.concat([_targets(), _targets().iloc[[0]]], ignore_index=True)

    with pytest.raises(ValueError, match="重复"):
        _build(target_weights=targets)
