from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.data.coverage import (
    CoveragePolicy,
    assess_configured_price_coverage,
    assess_price_coverage,
    audit_coverage_cache,
    coverage_manifest_path,
    finalize_coverage_manifest,
    load_coverage_manifest,
    write_coverage_manifest,
)
from quant.data.membership import write_membership_evidence


def _prices(rows: list[tuple[str, str, bool, str]]) -> pd.DataFrame:
    return pd.DataFrame(
        rows, columns=["date", "code", "is_suspended", "price_source"]
    ).assign(
        date=lambda frame: pd.to_datetime(frame["date"]),
        is_st=False,
        status_source="baostock",
    )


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
            "is_st": [False],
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
    assert manifest["schema_version"] == 2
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


def test_coverage_manifest_rejects_legacy_schema(tmp_path) -> None:
    manifest_path = tmp_path / "prices.coverage.json"
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-03",
        sources=["baostock"],
        bar_frequency="d",
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["schema_version"] = 1
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="不支持的行情覆盖清单版本"):
        load_coverage_manifest(manifest_path)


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


def test_finalized_manifest_binds_actual_cache_and_detects_tampering(
    tmp_path,
) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    prices = _prices(
        [
            ("2024-01-02", "600519", False, "baostock"),
            ("2024-01-03", "600519", False, "baostock"),
        ]
    )
    prices.to_parquet(cache, index=False)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-03",
        sources=["baostock"],
        bar_frequency="d",
    )

    finalize_coverage_manifest(
        manifest_path,
        cache_path=cache,
        prices=prices,
    )
    complete = load_coverage_manifest(manifest_path)
    assert complete["request_status"] == "complete"
    assert complete["cache_binding"]["price_source_lineage_ratio"] == 1.0
    assert complete["cache_binding"]["status_source_lineage_ratio"] == 1.0
    report = assess_configured_price_coverage(
        prices,
        coverage_config={
            "manifest_required": True,
            "require_cache_binding": True,
            "min_global_ratio": 1.0,
            "min_session_ratio": 1.0,
            "min_code_ratio": 1.0,
            "require_source_lineage": True,
        },
        default_manifest_path=manifest_path,
    )
    assert report.passed

    prices.assign(close=1.0).to_parquet(cache, index=False)
    tampered = assess_configured_price_coverage(
        prices,
        coverage_config={
            "manifest_required": True,
            "require_cache_binding": True,
        },
        default_manifest_path=manifest_path,
    )
    assert not tampered.passed
    assert any("已变化" in error for error in tampered.errors)


def test_manifest_cannot_finalize_legacy_cache_without_lineage(
    tmp_path,
) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "is_suspended": [False],
        }
    )
    prices.to_parquet(cache, index=False)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-02",
        sources=["baostock"],
        bar_frequency="d",
    )

    with pytest.raises(ValueError, match="缺少列.*price_source"):
        finalize_coverage_manifest(
            manifest_path,
            cache_path=cache,
            prices=prices,
        )
    requested = load_coverage_manifest(manifest_path)
    assert requested["request_status"] == "requested"
    report = assess_configured_price_coverage(
        prices,
        coverage_config={
            "manifest_required": True,
            "require_cache_binding": True,
            "require_source_lineage": False,
        },
        default_manifest_path=manifest_path,
    )
    assert not report.passed
    assert any("尚未完成实际缓存绑定" in error for error in report.errors)


def test_manifest_cannot_finalize_with_missing_expected_code(
    tmp_path,
) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    prices = _prices(
        [("2024-01-02", "600519", False, "baostock")]
    )
    prices.to_parquet(cache, index=False)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519", "000001"],
        requested_start="2024-01-02",
        requested_end="2024-01-02",
        sources=["baostock"],
        bar_frequency="d",
    )

    with pytest.raises(ValueError, match="未落盘代码.*000001"):
        finalize_coverage_manifest(
            manifest_path,
            cache_path=cache,
            prices=prices,
        )
    assert load_coverage_manifest(manifest_path)["request_status"] == "requested"


def test_manifest_cannot_finalize_without_status_lineage(tmp_path) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    prices = _prices(
        [("2024-01-02", "600519", False, "baostock")]
    ).assign(status_source="")
    prices.to_parquet(cache, index=False)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-02",
        sources=["baostock"],
        bar_frequency="d",
    )

    with pytest.raises(ValueError, match="status_source 完整率 0.00%"):
        finalize_coverage_manifest(
            manifest_path,
            cache_path=cache,
            prices=prices,
        )
    assert load_coverage_manifest(manifest_path)["request_status"] == "requested"


@pytest.mark.parametrize(
    ("lineage_column", "error_pattern"),
    [
        ("price_source", "落盘 price_source 完整率不足"),
        ("status_source", "落盘 status_source 完整率不足"),
    ],
)
def test_manifest_uses_actual_parquet_lineage_not_claimed_memory(
    tmp_path,
    lineage_column: str,
    error_pattern: str,
) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    claimed = _prices(
        [("2024-01-02", "600519", False, "baostock")]
    )
    claimed.assign(**{lineage_column: ""}).to_parquet(cache, index=False)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-02",
        sources=["baostock"],
        bar_frequency="d",
    )

    with pytest.raises(ValueError, match=error_pattern):
        finalize_coverage_manifest(
            manifest_path,
            cache_path=cache,
            prices=claimed,
        )
    assert load_coverage_manifest(manifest_path)["request_status"] == "requested"


def test_manifest_cannot_bind_legacy_cache_with_forged_memory_lineage(
    tmp_path,
) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    legacy = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "is_suspended": [False],
        }
    )
    legacy.to_parquet(cache, index=False)
    claimed = legacy.assign(
        price_source="baostock",
        status_source="baostock",
        is_st=False,
    )
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-02",
        sources=["baostock"],
        bar_frequency="d",
    )

    with pytest.raises(
        ValueError,
        match="落盘文件缺少列.*is_st.*price_source.*status_source",
    ):
        finalize_coverage_manifest(
            manifest_path,
            cache_path=cache,
            prices=claimed,
        )
    assert load_coverage_manifest(manifest_path)["request_status"] == "requested"


def test_cache_audit_never_infers_missing_lineage(tmp_path) -> None:
    cache = tmp_path / "prices.parquet"
    pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "is_suspended": [False],
        }
    ).to_parquet(cache, index=False)

    report = audit_coverage_cache(cache)

    assert report["schema_version"] == 2
    assert report["finalization_eligible"] is False
    assert report["trusted_for_research"] is False
    assert report["auto_repair"] is False
    assert "is_st" not in report["cache_columns"]
    assert "price_source" not in report["cache_columns"]
    assert "status_source" not in report["cache_columns"]
    assert any(
        issue.startswith(
            "cache_missing_columns:is_st,price_source,status_source"
        )
        for issue in report["issues"]
    )


def test_cache_audit_rejects_partial_expected_code_set(tmp_path) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    prices = _prices(
        [("2024-01-02", "600519", False, "baostock")]
    )
    prices.to_parquet(cache, index=False)
    write_coverage_manifest(
        manifest_path,
        universe="custom",
        expected_codes=["600519", "000001"],
        requested_start="2024-01-02",
        requested_end="2024-01-02",
        sources=["baostock"],
        bar_frequency="d",
    )

    report = audit_coverage_cache(cache)

    assert report["finalization_eligible"] is False
    assert report["observed_code_count"] == 1
    assert report["missing_expected_code_count"] == 1
    assert "cache_missing_expected_codes:1:000001" in report["issues"]


def test_cache_audit_reports_missing_target_without_creating_it(
    tmp_path,
) -> None:
    cache = tmp_path / "prices_pit.parquet"

    report = audit_coverage_cache(cache)

    assert report["schema_version"] == 2
    assert report["cache_exists"] is False
    assert report["issues"] == ["cache_missing"]
    assert report["auto_repair"] is False
    assert not cache.exists()


def test_point_in_time_membership_drives_expected_daily_matrix(
    tmp_path,
) -> None:
    cache = tmp_path / "prices.parquet"
    manifest_path = coverage_manifest_path(cache)
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03"])
    raw_prices = _prices(
        [
            ("2024-01-02", "000001", False, "baostock"),
            ("2024-01-02", "000002", False, "baostock"),
            ("2024-01-03", "000001", False, "baostock"),
            ("2024-01-03", "000002", False, "baostock"),
        ]
    )
    raw_prices.to_parquet(cache, index=False)
    membership = pd.DataFrame(
        {
            "date": sessions,
            "code": ["000001", "000002"],
            "membership_source": ["fixture", "fixture"],
        }
    )
    panel_path = tmp_path / "csi500_membership.parquet"
    panel_path, receipt_path = write_membership_evidence(
        panel_path,
        panel=membership,
        universe="csi500",
        provider="fixture",
        endpoint="fixture.query(date)",
        expected_sessions=sessions,
        min_members_per_session=1,
        max_members_per_session=1,
    )
    write_coverage_manifest(
        manifest_path,
        universe="csi500",
        expected_codes=["000001", "000002"],
        requested_start="2024-01-02",
        requested_end="2024-01-03",
        sources=["baostock"],
        bar_frequency="d",
    )
    finalize_coverage_manifest(
        manifest_path,
        cache_path=cache,
        prices=raw_prices,
        membership_panel_path=panel_path,
        membership_receipt_path=receipt_path,
    )
    daily_members = raw_prices.merge(
        membership[["date", "code"]],
        on=["date", "code"],
        how="inner",
    )

    report = assess_configured_price_coverage(
        daily_members,
        coverage_config={
            "manifest_required": True,
            "require_cache_binding": True,
            "require_point_in_time_membership": True,
            "min_global_ratio": 1.0,
            "min_session_ratio": 1.0,
            "min_code_ratio": 1.0,
            "require_source_lineage": True,
        },
        default_manifest_path=manifest_path,
    )

    assert report.passed
    assert report.expected_cell_count == 2
    assert report.observed_cell_count == 2
    assert report.manifest["membership_mode"] == "point_in_time"
    assert report.unverified_prefix_codes == []
