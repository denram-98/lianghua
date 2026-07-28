from __future__ import annotations

import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from quant.data.akshare_financials import fetch_akshare_financial_panel
from quant.data.financials import (
    FINANCIAL_FACTOR_COLUMNS,
    FinancialDataError,
    attach_financial_panel,
    attach_financials_from_cache,
    carry_forward_financials,
    latest_financial_coverage,
    needs_financial_enrich,
    save_financial_panel,
    validate_financial_coverage,
)


def _financial_row(date: str, code: str = "600519") -> dict:
    return {
        "date": pd.Timestamp(date),
        "code": code,
        "roe": 10.0,
        "net_margin": 20.0,
        "roa": 5.0,
        "profit_yoy": 8.0,
        "revenue_yoy": 6.0,
        "financial_ann_date": pd.Timestamp("2024-04-10"),
        "financial_end_date": pd.Timestamp("2024-03-31"),
        "financial_source": "akshare",
    }


def test_latest_partition_drives_financial_enrich_decision() -> None:
    rows = [_financial_row("2024-04-15")]
    latest = _financial_row("2024-04-16")
    for col in FINANCIAL_FACTOR_COLUMNS:
        latest[col] = np.nan
    rows.append(latest)
    prices = pd.DataFrame(rows)

    assert latest_financial_coverage(prices) == 0.0
    assert needs_financial_enrich(prices) is True


def test_carry_forward_financial_snapshot_to_new_price_day() -> None:
    first = _financial_row("2024-04-15")
    latest = {"date": pd.Timestamp("2024-04-16"), "code": "600519"}
    prices = pd.DataFrame([first, latest])

    out = carry_forward_financials(prices)

    assert out.iloc[-1]["roe"] == 10.0
    assert out.iloc[-1]["financial_ann_date"] == pd.Timestamp("2024-04-10")
    assert needs_financial_enrich(out) is False


def test_financial_coverage_requires_pit_lineage() -> None:
    prices = pd.DataFrame([_financial_row("2024-04-15")]).drop(
        columns=["financial_ann_date"]
    )

    errors = validate_financial_coverage(prices, require_lineage=True)

    assert any("PIT" in error for error in errors)


def test_attach_financials_from_shared_cache(tmp_path) -> None:
    cache = tmp_path / "prices.parquet"
    pd.DataFrame([_financial_row("2024-04-15")]).to_parquet(cache, index=False)
    prices = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-04-15")],
            "code": ["600519"],
            "close": [100.0],
        }
    )

    out = attach_financials_from_cache(prices, cache)

    assert out.iloc[0]["roe"] == 10.0
    assert out.iloc[0]["financial_source"] == "akshare"


def test_attach_financials_missing_cache_fails_closed(tmp_path) -> None:
    with pytest.raises(FinancialDataError, match="不存在"):
        attach_financials_from_cache(
            pd.DataFrame({"date": [], "code": []}),
            tmp_path / "missing.parquet",
            strict=True,
        )


def test_shared_panel_aligns_same_snapshot_to_any_daily_prices(tmp_path) -> None:
    panel_path = tmp_path / "financial_snapshots.parquet"
    panel = pd.DataFrame(
        {
            "code": ["600519"],
            "ann_date": [pd.Timestamp("2024-04-10")],
            "end_date": [pd.Timestamp("2024-03-31")],
            "roe": [18.0],
            "net_margin": [25.0],
            "roa": [9.0],
            "profit_yoy": [8.0],
            "revenue_yoy": [7.0],
            "source": ["akshare"],
        }
    )
    save_financial_panel(panel, panel_path)
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-04-10", "2024-04-11"]),
            "code": ["600519", "600519"],
            "close": [100.0, 101.0],
        }
    )

    out = attach_financial_panel(
        prices, panel_path, announcement_lag_days=1
    )

    assert pd.isna(out.iloc[0]["roe"])
    assert out.iloc[1]["roe"] == 18.0
    assert out.iloc[1]["financial_source"] == "akshare"


def test_akshare_adapter_maps_metrics_and_uses_update_date(monkeypatch) -> None:
    raw = pd.DataFrame(
        {
            "REPORT_DATE": ["2024-03-31"],
            "NOTICE_DATE": ["2024-04-20"],
            "UPDATE_DATE": ["2024-04-25"],
            "ROEJQ": [12.0],
            "ZZCJLL": [6.0],
            "XSMLL": [50.0],
            "XSJLL": [25.0],
            "EPSJB": [1.2],
            "PARENTNETPROFITTZ": [8.0],
            "TOTALOPERATEREVETZ": [7.0],
        }
    )
    fake = SimpleNamespace(
        stock_financial_analysis_indicator_em=lambda **_: raw.copy()
    )
    monkeypatch.setitem(sys.modules, "akshare", fake)

    out = fetch_akshare_financial_panel(
        ["600519"], start_date="2024-01-01", request_interval_seconds=0
    )

    assert out.iloc[0]["ann_date"] == pd.Timestamp("2024-04-25")
    assert out.iloc[0]["roe"] == 12.0
    assert out.iloc[0]["revenue_yoy"] == 7.0


def test_akshare_adapter_retries_transient_failure(monkeypatch) -> None:
    calls = {"count": 0}
    raw = pd.DataFrame(
        {
            "REPORT_DATE": ["2024-03-31"],
            "NOTICE_DATE": ["2024-04-20"],
            "UPDATE_DATE": ["2024-04-20"],
            "ROEJQ": [12.0],
        }
    )

    def fetch(**_):
        calls["count"] += 1
        if calls["count"] < 3:
            raise TypeError("temporary None response")
        return raw.copy()

    monkeypatch.setitem(
        sys.modules,
        "akshare",
        SimpleNamespace(stock_financial_analysis_indicator_em=fetch),
    )

    out = fetch_akshare_financial_panel(
        ["600519"],
        start_date="2024-01-01",
        request_interval_seconds=0,
        max_retries=3,
    )

    assert calls["count"] == 3
    assert out.iloc[0]["roe"] == 12.0
