"""元数据 enrichment 单元测试。"""
from __future__ import annotations

import pandas as pd

from quant.data.metadata import (
    apply_metadata_to_prices,
    infer_suspended_rows,
    metadata_needs_refresh,
)


def test_metadata_needs_refresh_unknown():
    df = pd.DataFrame(
        {
            "industry": ["UNKNOWN", "UNKNOWN"],
            "is_st": [False, False],
            "volume": [100, 200],
            "close": [10.0, 11.0],
        }
    )
    assert metadata_needs_refresh(df)


def test_metadata_needs_refresh_ok():
    df = pd.DataFrame(
        {
            "industry": ["银行", "饮料"],
            "is_st": [False, True],
            "volume": [100, 0],
            "close": [10.0, 11.0],
        }
    )
    assert not metadata_needs_refresh(df)


def test_infer_suspended_zero_volume():
    df = pd.DataFrame({"volume": [0, 100], "close": [10.0, 10.0]})
    flags = infer_suspended_rows(df)
    assert flags.iloc[0]
    assert not flags.iloc[1]


def test_apply_metadata_to_prices():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "volume": [1000],
            "close": [10.0],
            "open": [9.9],
            "high": [10.1],
            "low": [9.8],
        }
    )
    out = apply_metadata_to_prices(
        df,
        {"600519": False},
        {"600519": "饮料"},
    )
    assert out.iloc[0]["industry"] == "饮料"
    assert not bool(out.iloc[0]["is_st"])


def test_apply_metadata_preserves_native_st_and_suspension_flags():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "volume": [1000],
            "close": [10.0],
            "open": [10.0],
            "high": [10.0],
            "low": [10.0],
            "is_st": [True],
            "is_suspended": [True],
        }
    )

    out = apply_metadata_to_prices(
        df,
        {"600519": False},
        {"600519": "饮料"},
    )

    assert bool(out.iloc[0]["is_st"])
    assert bool(out.iloc[0]["is_suspended"])


def test_real_loader_rehydrates_cache(tmp_path):
    from unittest.mock import patch

    from quant.data.real_loader import RealDataLoader

    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "open": [10.0],
            "high": [10.2],
            "low": [9.8],
            "close": [10.1],
            "volume": [1000],
            "amount": [10100.0],
            "adj_factor": [1.0],
            "is_suspended": [False],
            "is_st": [False],
            "industry": ["UNKNOWN"],
        }
    )
    sample.to_parquet(cache, index=False)

    enriched = sample.copy()
    enriched["industry"] = "饮料"

    with patch(
        "quant.data.real_loader.enrich_prices_with_tushare",
        return_value=enriched,
    ), patch(
        "quant.data.real_loader.resolve_tushare_token",
        return_value="fake-token",
    ):
        loader = RealDataLoader(
            cache_path=cache,
            use_cache_if_exists=True,
            rehydrate_cache_metadata=True,
            persist_metadata_to_cache=True,
            use_tushare_metadata=True,
        )
        out = loader.load_prices("2024-01-01", "2024-12-31")

    assert out.iloc[0]["industry"] == "饮料"
    refreshed = pd.read_parquet(cache)
    assert refreshed.iloc[0]["industry"] == "饮料"
