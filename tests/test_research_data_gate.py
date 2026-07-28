"""研究入口的数据完整性 fail-closed 接线测试。"""
from __future__ import annotations

import json
from unittest.mock import patch

import pandas as pd
import pytest

from quant.data.coverage import write_coverage_manifest
from research.pipeline import _common


def _experiment(manifest_path) -> dict:
    return {
        "strategy": {
            "factor_weights": {"value": 0.0},
            "financial_factor": {"min_metrics_per_stock": 3},
        },
        "data": {
            "cache_dir": "unused",
            "cache_file": "prices.parquet",
            "financial": {},
            "coverage": {
                "enabled": True,
                "manifest_required": True,
                "manifest_path": str(manifest_path),
                "min_global_ratio": 1.0,
                "min_session_ratio": 1.0,
                "min_code_ratio": 1.0,
                "require_source_lineage": True,
            },
        },
    }


def _prices(*, source: str = "baostock") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "code": ["600519", "600519"],
            "is_suspended": [False, False],
            "price_source": [source, source],
        }
    )


def test_research_gate_writes_report_when_coverage_passes(tmp_path):
    manifest = tmp_path / "prices.coverage.json"
    write_coverage_manifest(
        manifest,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-03",
        sources=["baostock"],
        bar_frequency="d",
    )
    report_dir = tmp_path / "reports"

    with patch.object(_common, "load_experiment", return_value=_experiment(manifest)):
        with patch.object(_common, "precheck_data", return_value=[]):
            with patch.object(_common, "_ensure_report_dir", return_value=report_dir):
                _common.validate_strategy_data(_prices())

    report = json.loads((report_dir / "latest_coverage.json").read_text("utf-8"))
    assert report["passed"] is True


def test_research_gate_fails_closed_and_keeps_report(tmp_path):
    manifest = tmp_path / "prices.coverage.json"
    write_coverage_manifest(
        manifest,
        universe="custom",
        expected_codes=["600519"],
        requested_start="2024-01-02",
        requested_end="2024-01-03",
        sources=["baostock"],
        bar_frequency="d",
    )
    report_dir = tmp_path / "reports"

    with patch.object(_common, "load_experiment", return_value=_experiment(manifest)):
        with patch.object(_common, "precheck_data", return_value=[]):
            with patch.object(_common, "_ensure_report_dir", return_value=report_dir):
                with pytest.raises(RuntimeError, match="行情来源血缘不完整"):
                    _common.validate_strategy_data(_prices(source=""))

    report = json.loads(
        (report_dir / "latest_coverage.json").read_text("utf-8")
    )
    assert report["passed"] is False
