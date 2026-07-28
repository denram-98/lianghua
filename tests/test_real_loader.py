from unittest.mock import MagicMock, patch

import pandas as pd

from quant.data.coverage import load_coverage_manifest
from quant.data.fetchers.base import MultiSourceFetcher
from quant.data.fetchers.akshare_source import AkshareSource
from quant.data.real_loader import RealDataLoader, build_fetcher


def test_build_fetcher_default():
    f = build_fetcher(["akshare"])
    assert len(f.sources) == 1
    assert f.sources[0].name == "akshare"


def test_multi_source_fallback():
    ok = MagicMock()
    ok.name = "ok"
    ok.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-02"],
            "code": ["600519"],
            "open": [1.0],
            "high": [1.1],
            "low": [0.9],
            "close": [1.05],
            "volume": [1000],
            "amount": [1050.0],
        }
    )
    bad = MagicMock()
    bad.name = "bad"
    bad.fetch_daily.side_effect = RuntimeError("fail")

    fetcher = MultiSourceFetcher([bad, ok], sleep_range=(0.0, 0.0))
    df = fetcher.fetch_daily("600519", "2024-01-01", "2024-01-10")
    assert len(df) == 1
    bad.fetch_daily.assert_called_once()
    ok.fetch_daily.assert_called_once()


def test_real_loader_incremental_update(tmp_path):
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
            "industry": ["白酒"],
        }
    )
    sample.to_parquet(cache, index=False)

    delta = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-03"]),
            "code": ["600519"],
            "open": [10.1],
            "high": [10.3],
            "low": [9.9],
            "close": [10.2],
            "volume": [1100],
            "amount": [11220.0],
            "adj_factor": [1.0],
            "is_suspended": [False],
            "is_st": [False],
            "industry": ["白酒"],
        }
    )

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=True,
        incremental_through_signal_day=True,
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    with patch.object(RealDataLoader, "_fetch_and_build", return_value=delta) as mocked:
        with patch(
            "quant.data.real_loader.signal_reference_trading_day",
            return_value=pd.Timestamp("2024-01-03"),
        ):
            out = loader.load_prices("2024-01-01", "2024-01-04")

    assert len(out) == 2
    assert out["date"].max() == pd.Timestamp("2024-01-03")
    mocked.assert_called_once()
    args = mocked.call_args[0]
    assert args[1] == "2024-01-03"
    assert args[2] == "2024-01-03"


def test_incremental_update_persists_carried_financial_snapshot(tmp_path):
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
            "roe": [10.0],
            "net_margin": [20.0],
            "roa": [5.0],
            "profit_yoy": [8.0],
            "revenue_yoy": [6.0],
            "financial_ann_date": pd.to_datetime(["2023-10-30"]),
            "financial_end_date": pd.to_datetime(["2023-09-30"]),
            "financial_source": ["akshare"],
        }
    )
    sample.to_parquet(cache, index=False)

    delta = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-03"]),
            "code": ["600519"],
            "open": [10.1],
            "high": [10.3],
            "low": [9.9],
            "close": [10.2],
            "volume": [1100],
            "amount": [11220.0],
        }
    )
    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=True,
        incremental_through_signal_day=True,
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )

    with patch.object(RealDataLoader, "_fetch_and_build", return_value=delta):
        with patch(
            "quant.data.real_loader.signal_reference_trading_day",
            return_value=pd.Timestamp("2024-01-03"),
        ):
            loader.load_prices("2024-01-01", "2024-01-04")

    persisted = pd.read_parquet(cache).sort_values("date")
    latest = persisted.iloc[-1]
    assert latest["roe"] == 10.0
    assert latest["net_margin"] == 20.0
    assert latest["financial_ann_date"] == pd.Timestamp("2023-10-30")
    assert latest["financial_source"] == "akshare"


def test_existing_cache_with_null_latest_financials_is_repaired(tmp_path):
    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "code": ["600519", "600519"],
            "open": [10.0, 10.1],
            "high": [10.2, 10.3],
            "low": [9.8, 9.9],
            "close": [10.1, 10.2],
            "volume": [1000, 1100],
            "amount": [10100.0, 11220.0],
            "roe": [10.0, None],
            "net_margin": [20.0, None],
            "roa": [5.0, None],
            "profit_yoy": [8.0, None],
            "revenue_yoy": [6.0, None],
            "financial_ann_date": pd.to_datetime(["2023-10-30", None]),
            "financial_end_date": pd.to_datetime(["2023-09-30", None]),
            "financial_source": ["akshare", None],
        }
    )
    sample.to_parquet(cache, index=False)
    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=False,
        enrich_financials=True,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )

    with patch("quant.data.real_loader.financial_refresh_due", return_value=False):
        with patch("quant.data.real_loader.enrich_prices_with_financials") as enrich:
            loader.load_prices("2024-01-01", "2024-01-04")

    enrich.assert_not_called()
    latest = pd.read_parquet(cache).sort_values("date").iloc[-1]
    assert latest["roe"] == 10.0
    assert latest["financial_ann_date"] == pd.Timestamp("2023-10-30")
    assert latest["financial_source"] == "akshare"
    assert not cache.with_suffix(".parquet.tmp").exists()


def test_real_loader_skips_incremental_when_cache_is_current(tmp_path):
    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-03", "2024-01-04"]),
            "code": ["600519", "600519"],
            "open": [10.0, 10.1],
            "high": [10.2, 10.3],
            "low": [9.8, 9.9],
            "close": [10.1, 10.2],
            "volume": [1000, 1100],
            "amount": [10100.0, 11220.0],
            "adj_factor": [1.0, 1.0],
            "is_suspended": [False, False],
            "is_st": [False, False],
            "industry": ["白酒", "白酒"],
        }
    )
    sample.to_parquet(cache, index=False)

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=True,
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    with patch.object(RealDataLoader, "_fetch_and_build") as mocked:
        out = loader.load_prices("2024-01-01", "2024-01-04")

    assert len(out) == 2
    mocked.assert_not_called()


def test_real_loader_backfills_missing_codes_on_signal_day(tmp_path):
    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-03", "2024-01-04", "2024-01-04"]),
            "code": ["600519", "600519", "000001"],
            "open": [10.0, 10.1, 5.0],
            "high": [10.2, 10.3, 5.1],
            "low": [9.8, 9.9, 4.9],
            "close": [10.1, 10.2, 5.05],
            "volume": [1000, 1100, 900],
            "amount": [10100.0, 11220.0, 4545.0],
            "adj_factor": [1.0, 1.0, 1.0],
            "is_suspended": [False, False, False],
            "is_st": [False, False, False],
            "industry": ["白酒", "白酒", "银行"],
        }
    )
    sample.to_parquet(cache, index=False)

    delta = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-03"]),
            "code": ["000001"],
            "open": [5.0],
            "high": [5.1],
            "low": [4.9],
            "close": [5.05],
            "volume": [900],
            "amount": [4545.0],
            "adj_factor": [1.0],
            "is_suspended": [False],
            "is_st": [False],
            "industry": ["银行"],
        }
    )

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=True,
        incremental_through_signal_day=True,
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    with patch.object(RealDataLoader, "_fetch_and_build", return_value=delta) as mocked:
        with patch(
            "quant.data.real_loader.signal_reference_trading_day",
            return_value=pd.Timestamp("2024-01-03"),
        ):
            out = loader.load_prices("2024-01-01", "2024-01-04")

    assert len(out) == 4
    mocked.assert_called_once()
    args = mocked.call_args[0]
    assert args[0] == ["000001"]
    assert args[1] == "2024-01-03"
    assert not out[(out["date"] == "2024-01-03") & (out["code"] == "000001")].empty


def test_real_loader_checkpoint_writes_per_symbol(tmp_path):
    cache = tmp_path / "prices.parquet"
    rows = []

    def fake_fetch(self, code, start, end):
        return pd.DataFrame(
            {
                "date": pd.to_datetime([f"2024-01-02 09:35:00"]),
                "code": [code],
                "open": [10.0],
                "high": [10.2],
                "low": [9.8],
                "close": [10.1],
                "volume": [1000],
                "amount": [10100.0],
            }
        )

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=False,
        checkpoint_per_symbol=True,
        bar_frequency="5",
        codes=["600519", "000001"],
        universe="custom",
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    fetcher = MagicMock()
    fetcher.fetch_daily.side_effect = lambda code, start, end: fake_fetch(
        fetcher, code, start, end
    )
    with patch.object(RealDataLoader, "_build_fetcher", return_value=fetcher):
        loader.load_prices("2024-01-01", "2024-01-10")

    assert cache.exists()
    out = pd.read_parquet(cache)
    assert out["code"].nunique() == 2
    assert len(out) == 2


def test_real_loader_intraday_fills_missing_universe(tmp_path):
    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02 09:35:00"]),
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
            "industry": ["白酒"],
        }
    )
    sample.to_parquet(cache, index=False)

    delta = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02 09:35:00"]),
            "code": ["000001"],
            "open": [5.0],
            "high": [5.1],
            "low": [4.9],
            "close": [5.05],
            "volume": [900],
            "amount": [4545.0],
            "adj_factor": [1.0],
            "is_suspended": [False],
            "is_st": [False],
            "industry": ["银行"],
        }
    )

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        bar_frequency="5",
        codes=["600519", "000001"],
        universe="custom",
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    with patch.object(RealDataLoader, "_fetch_and_build", return_value=delta) as mocked:
        out = loader.load_prices("2024-01-01", "2024-01-10")

    assert out["code"].nunique() == 2
    mocked.assert_called_once()
    assert mocked.call_args[0][0] == ["000001"]


def test_real_loader_intraday_skips_when_universe_complete(tmp_path):
    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02 09:35:00", "2024-01-02 09:35:00"]),
            "code": ["600519", "000001"],
            "open": [10.0, 5.0],
            "high": [10.2, 5.1],
            "low": [9.8, 4.9],
            "close": [10.1, 5.05],
            "volume": [1000, 900],
            "amount": [10100.0, 4545.0],
            "adj_factor": [1.0, 1.0],
            "is_suspended": [False, False],
            "is_st": [False, False],
            "industry": ["白酒", "银行"],
        }
    )
    sample.to_parquet(cache, index=False)

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        bar_frequency="5",
        codes=["600519", "000001"],
        universe="custom",
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    with patch.object(RealDataLoader, "_fetch_and_build") as mocked:
        out = loader.load_prices("2024-01-01", "2024-01-10")

    assert out["code"].nunique() == 2
    mocked.assert_not_called()


def test_real_loader_uses_cache(tmp_path):
    cache = tmp_path / "prices.parquet"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "code": ["600519", "600519"],
            "open": [10.0, 10.1],
            "high": [10.2, 10.3],
            "low": [9.8, 9.9],
            "close": [10.1, 10.2],
            "volume": [1000, 1100],
            "amount": [10100.0, 11220.0],
            "adj_factor": [1.0, 1.0],
            "is_suspended": [False, False],
            "is_st": [False, False],
            "industry": ["白酒", "白酒"],
        }
    )
    sample.to_parquet(cache, index=False)

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=False,
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    out = loader.load_prices("2024-01-01", "2024-01-31")
    assert len(out) == 2
    assert out["code"].nunique() == 1


def test_multi_source_supplement_missing_fields():
    primary = MagicMock()
    primary.name = "primary"
    primary.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-02"],
            "code": ["600519"],
            "open": [10.0],
            "high": [10.2],
            "low": [9.9],
            "close": [10.1],
            "volume": [1000],
            "amount": [None],
        }
    )
    fallback = MagicMock()
    fallback.name = "fallback"
    fallback.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-02"],
            "code": ["600519"],
            "open": [10.0],
            "high": [10.2],
            "low": [9.9],
            "close": [10.1],
            "volume": [1000],
            "amount": [10100.0],
        }
    )
    fetcher = MultiSourceFetcher(
        [primary, fallback],
        sleep_range=(0.0, 0.0),
        supplement_missing_fields=True,
        supplement_max_sources=1,
    )
    out = fetcher.fetch_daily("600519", "2024-01-01", "2024-01-10")
    assert float(out.iloc[0]["amount"]) == 10100.0
    assert out.iloc[0]["price_source"] == "primary"
    assert out.iloc[0]["fallback_sources"] == "fallback"
    primary.fetch_daily.assert_called_once()
    fallback.fetch_daily.assert_called_once()


def test_multi_source_supplements_missing_dates_with_lineage():
    primary = MagicMock()
    primary.name = "primary"
    primary.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-02"],
            "code": ["600519"],
            "open": [10.0],
            "high": [10.2],
            "low": [9.9],
            "close": [10.1],
            "volume": [1000],
            "amount": [10100.0],
        }
    )
    fallback = MagicMock()
    fallback.name = "fallback"
    fallback.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-03"],
            "code": ["600519"],
            "open": [10.1],
            "high": [10.3],
            "low": [10.0],
            "close": [10.2],
            "volume": [1100],
            "amount": [11220.0],
        }
    )
    fetcher = MultiSourceFetcher(
        [primary, fallback],
        sleep_range=(0.0, 0.0),
        supplement_missing_dates=True,
        supplement_max_sources=1,
    )

    out = fetcher.fetch_daily("600519", "2024-01-02", "2024-01-03")

    assert out["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
    ]
    assert out["price_source"].tolist() == ["primary", "fallback"]
    assert out["fallback_sources"].tolist() == ["", "fallback"]


def test_real_loader_manifest_keeps_failed_symbols(tmp_path):
    cache = tmp_path / "prices.parquet"
    fetcher = MagicMock()

    def fetch(code, start, end):
        if code == "000001":
            raise RuntimeError("upstream failed")
        return pd.DataFrame(
            {
                "date": pd.to_datetime(["2024-01-02"]),
                "code": [code],
                "open": [10.0],
                "high": [10.2],
                "low": [9.8],
                "close": [10.1],
                "volume": [1000],
                "amount": [10100.0],
                "price_source": ["fake"],
                "fallback_sources": [""],
            }
        )

    fetcher.fetch_daily.side_effect = fetch
    loader = RealDataLoader(
        universe="custom",
        codes=["600519", "000001"],
        sources=["fake"],
        cache_path=cache,
        use_cache_if_exists=False,
        enrich_financials=False,
        enrich_industry=False,
        coverage_manifest_enabled=True,
    )

    with patch.object(RealDataLoader, "_build_fetcher", return_value=fetcher):
        out = loader.load_prices("2024-01-02", "2024-01-03")

    assert out["code"].tolist() == ["600519"]
    manifest = load_coverage_manifest(tmp_path / "prices.coverage.json")
    assert manifest["expected_codes"] == ["000001", "600519"]


def test_multi_source_circuit_breaker_opens_after_failures():
    bad = MagicMock()
    bad.name = "bad"
    bad.fetch_daily.side_effect = RuntimeError("fail")
    ok = MagicMock()
    ok.name = "ok"
    ok.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-02"],
            "code": ["600519"],
            "open": [1.0],
            "high": [1.1],
            "low": [0.9],
            "close": [1.0],
            "volume": [1000],
            "amount": [1000.0],
        }
    )
    fetcher = MultiSourceFetcher(
        [bad, ok],
        sleep_range=(0.0, 0.0),
        circuit_fail_threshold=1,
        circuit_cooldown_seconds=3600,
        in_memory_cache_ttl_seconds=0,
    )
    fetcher.fetch_daily("600519", "2024-01-01", "2024-01-10")
    fetcher.fetch_daily("000001", "2024-01-01", "2024-01-10")
    assert bad.fetch_daily.call_count == 1
    assert ok.fetch_daily.call_count == 2
