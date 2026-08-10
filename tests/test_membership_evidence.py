"""历史指数成分的 point-in-time 证据契约。"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.data.membership import (
    apply_point_in_time_membership,
    build_membership_panel,
    load_membership_evidence,
    membership_union_codes,
    write_membership_evidence,
)


def test_daily_membership_is_observed_without_inter_session_inference(
    tmp_path,
) -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03"])
    snapshots = {
        "2024-01-02": ["600519", "000001"],
        "2024-01-03": ["600519", "000002"],
    }
    calls: list[str] = []

    def query(date: str) -> list[str]:
        calls.append(date)
        return snapshots[date]

    panel = build_membership_panel(
        sessions,
        query=query,
        provider="fixture",
        min_members_per_session=2,
        max_members_per_session=2,
    )
    panel_path = tmp_path / "membership.parquet"
    _, receipt_path = write_membership_evidence(
        panel_path,
        panel=panel,
        universe="csi500",
        provider="fixture",
        endpoint="fixture.query(date)",
        expected_sessions=sessions,
        min_members_per_session=2,
        max_members_per_session=2,
    )
    loaded, receipt = load_membership_evidence(
        panel_path,
        receipt_path=receipt_path,
        expected_universe="csi500",
        expected_provider="fixture",
    )

    assert calls == ["2024-01-02", "2024-01-03"]
    assert membership_union_codes(loaded) == ["000001", "000002", "600519"]
    assert receipt["membership_mode"] == "point_in_time"
    assert receipt["query_grain"] == "one_snapshot_per_trading_session"
    assert receipt["inter_session_inference"] is False


def test_membership_receipt_rejects_artifact_or_self_hash_tampering(
    tmp_path,
) -> None:
    sessions = pd.to_datetime(["2024-01-02"])
    panel = build_membership_panel(
        sessions,
        query=lambda _: ["600519"],
        provider="fixture",
    )
    panel_path = tmp_path / "membership.parquet"
    _, receipt_path = write_membership_evidence(
        panel_path,
        panel=panel,
        universe="csi500",
        provider="fixture",
        endpoint="fixture.query(date)",
        expected_sessions=sessions,
        min_members_per_session=1,
        max_members_per_session=1,
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["universe"] = "csi300"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    with pytest.raises(ValueError, match="evidence_sha256"):
        load_membership_evidence(panel_path, receipt_path=receipt_path)


def test_membership_rejects_missing_session_and_duplicate_key(tmp_path) -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03"])
    panel = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-02"]),
            "code": ["600519", "600519"],
            "membership_source": ["fixture", "fixture"],
        }
    )

    with pytest.raises(ValueError, match=r"重复 date\+code"):
        write_membership_evidence(
            tmp_path / "membership.parquet",
            panel=panel,
            universe="csi500",
            provider="fixture",
            endpoint="fixture.query(date)",
            expected_sessions=sessions,
            min_members_per_session=1,
            max_members_per_session=2,
        )


def test_prices_are_filtered_by_same_day_membership_not_union() -> None:
    membership = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2024-01-02", "2024-01-03"]
            ),
            "code": ["000001", "000002"],
            "membership_source": ["fixture", "fixture"],
        }
    )
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2024-01-02",
                    "2024-01-02",
                    "2024-01-03",
                    "2024-01-03",
                ]
            ),
            "code": ["000001", "000002", "000001", "000002"],
            "close": [10.0, 20.0, 11.0, 21.0],
        }
    )

    result = apply_point_in_time_membership(prices, membership)

    assert list(zip(result["date"], result["code"])) == [
        (pd.Timestamp("2024-01-02"), "000001"),
        (pd.Timestamp("2024-01-03"), "000002"),
    ]
