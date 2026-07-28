from __future__ import annotations

import json

import pandas as pd

from quant.data.coverage import (
    CoveragePolicy,
    assess_configured_price_coverage,
    assess_price_coverage,
    coverage_manifest_path,
    load_coverage_manifest,
    write_coverage_manifest,
)


def _prices(rows: list[tuple[str, str, bool, str]]) -> pd.DataFrame:
    return pd.DataFrame(
        rows, columns=["date", "code", "is_suspended", "price_source"]
    ).assign(date=lambda frame: pd.to_datetime(frame["date"]))


def test_complete_coverage_accepts_explicit_suspension_row() -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    prices = _prices(
        [
            ("2024-01-02", "600519", False, "baostock"),
            ("2024-01-03", "600519", True, "baostock"),
            ("2024-01-04", "600519", False, "baostock"),
            ("2024-01-02", "000001", False, "baostock"),
            ("2024-01-03", "000001", False, "baostock"),
            ("2024-01-04", "000001", False, "baostock"),
        ]
    )

    report = assess_price_coverage(
        prices,
        expected_codes=["600519", "000001"],
        expected_sessions=sessions,
        policy=CoveragePolicy(
            min_global_ratio=1.0,
            min_session_ratio=1.0,
            min_code_ratio=1.0,
        ),
    )

    assert report.passed
    assert report.explicit_suspension_rows == 1
    assert report.unexplained_gap_count == 0


def test_missing_internal_date_fails_closed() -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    prices = _prices(
        [
            ("2024-01-02", "600519", False, "baostock"),
            ("2024-01-04", "600519", False, "baostock"),
        ]
    )

    report = assess_price_coverage(
        prices,
        expected_codes=["600519"],
        expected_sessions=sessions,
        policy=CoveragePolicy(
            min_global_ratio=1.0,
            min_session_ratio=1.0,
            min_code_ratio=1.0,
        ),
    )

    assert not report.passed
    assert report.unexplained_gap_count == 1
    assert report.gap_examples == [{"date": "2024-01-03", "code": "600519"}]


def test_missing_entire_code_and_session_are_reported() -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03"])
    prices = _prices(
        [("2024-01-02", "600519", False, "baostock")]
    )

    report = assess_price_coverage(
        prices,
        expected_codes=["600519", "000001"],
        expected_sessions=sessions,
        policy=CoveragePolicy(
            min_global_ratio=0.5,
            min_session_ratio=0.5,
            min_code_ratio=0.5,
        ),
    )

    assert not report.passed
    assert report.missing_codes == ["000001"]
    assert report.missing_sessions == ["2024-01-03"]


def test_late_first_observation_is_reported_but_not_treated_as_gap() -> None:
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    prices = _prices(
        [
            ("2024-01-03", "600519", False, "baostock"),
            ("2024-01-04", "600519", False, "baostock"),
        ]
    )

    report = assess_price_coverage(
        prices,
        expected_codes=["600519"],
        expected_sessions=sessions,
        policy=CoveragePolicy(
            min_global_ratio=1.0,
            min_session_ratio=1.0,
            min_code_ratio=1.0,
        ),
    )

    assert report.passed
    assert report.unverified_prefix_codes == ["600519"]


def test_missing_source_lineage_fails_closed() -> None:
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "is_suspended": [False],
        }
    )

    report = assess_price_coverage(
        prices,
        expected_codes=["600519"],
        expected_sessions=pd.to_datetime(["2024-01-02"]),
    )

    assert not report.passed
    assert any("来源血缘" in error for error in report.errors)


def test_manifest_roundtrip_and_configured_gate(tmp_path) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-03",
        sources=["baostock"],
        bar_frequency="d",
    )

    manifest = load_coverage_manifest(manifest_path)
    assert manifest["expected_codes"] == ["600519"]
    prices = _prices(
        [
            ("2024-01-02", "600519", False, "baostock"),
            ("2024-01-03", "600519", False, "baostock"),
        ]
    )
    report = assess_configured_price_coverage(
        prices,
        coverage_config={
            "manifest_required": True,
            "min_global_ratio": 1.0,
            "min_session_ratio": 1.0,
            "min_code_ratio": 1.0,
            "require_source_lineage": True,
        },
        default_manifest_path=manifest_path,
    )

    assert report.passed
    assert json.loads(json.dumps(report.to_dict()))["global_ratio"] == 1.0


def test_configured_gate_rejects_missing_manifest(tmp_path) -> None:
    prices = _prices(
        [("2024-01-02", "600519", False, "baostock")]
    )

    report = assess_configured_price_coverage(
        prices,
        coverage_config={"manifest_required": True},
        default_manifest_path=tmp_path / "missing.coverage.json",
    )

    assert not report.passed
    assert "权威行情覆盖清单" in report.errors[0]
