from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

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


def test_pit_coverage_does_not_require_historical_union_on_target_day(tmp_path):
    cache = tmp_path / "prices.parquet"
    manifest = tmp_path / "prices.coverage.json"
    sample = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-03", "2024-01-04"]),
            "code": ["000001", "600519"],
            "open": [5.0, 10.0],
            "high": [5.1, 10.2],
            "low": [4.9, 9.8],
            "close": [5.0, 10.1],
            "volume": [900, 1000],
            "amount": [4500.0, 10100.0],
            "adj_factor": [1.0, 1.0],
            "is_suspended": [False, False],
            "is_st": [False, False],
            "price_source": ["fake", "fake"],
            "status_source": ["fake", "fake"],
        }
    )
    sample.to_parquet(cache, index=False)
    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=True,
        codes=["000001", "600519"],
        universe="custom",
        sources=["fake"],
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
        coverage_manifest_enabled=True,
        coverage_manifest_file=manifest,
    )

    with patch.object(RealDataLoader, "_fetch_and_build") as mocked:
        out = loader.load_prices("2024-01-01", "2024-01-04")

    assert set(out["code"]) == {"000001", "600519"}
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


def test_real_loader_checkpoint_writes_in_configured_batches(tmp_path):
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
        checkpoint_interval_symbols=2,
        bar_frequency="5",
        codes=["600519", "000001", "000002", "000003", "000004"],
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
        with patch.object(
            loader,
            "_persist_checkpoint",
            wraps=loader._persist_checkpoint,
        ) as persist:
            loader.load_prices("2024-01-01", "2024-01-10")

    assert cache.exists()
    out = pd.read_parquet(cache)
    assert persist.call_count == 3
    assert out["code"].nunique() == 5
    assert len(out) == 5


def test_checkpoint_write_failure_preserves_previous_cache(
    tmp_path,
    monkeypatch,
):
    cache = tmp_path / "prices.parquet"
    previous = pd.DataFrame({"sentinel": [1]})
    previous.to_parquet(cache, index=False)
    original_bytes = cache.read_bytes()
    loader = RealDataLoader(checkpoint_per_symbol=True)

    def fail_after_partial_write(self, path, *, index=False):
        del self, index
        Path(path).write_bytes(b"partial")
        raise OSError("simulated interruption")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail_after_partial_write)

    with pytest.raises(OSError, match="simulated interruption"):
        loader._persist_checkpoint(
            cache,
            pd.DataFrame({"sentinel": [2]}),
            code="600519",
            index=1,
            total=2,
        )

    assert cache.read_bytes() == original_bytes
    assert list(tmp_path.glob(".prices.parquet.*.tmp")) == []


def test_real_loader_checkpoint_flushes_before_trailing_failure(
    tmp_path: Path,
    monkeypatch,
):
    cache = tmp_path / "prices.parquet"
    writes: list[tuple[int, str]] = []

    class FakeFetcher:
        def fetch_daily(self, code, start, end):
            del start, end
            if code == "000003":
                raise RuntimeError("simulated trailing failure")
            return pd.DataFrame(
                {
                    "date": pd.to_datetime(["2024-01-02"]),
                    "code": [code],
                    "open": [10.0],
                    "high": [10.0],
                    "low": [10.0],
                    "close": [10.0],
                    "volume": [100.0],
                    "amount": [1000.0],
                    "is_st": [False],
                    "is_suspended": [False],
                    "price_source": ["fake"],
                    "status_source": ["fake"],
                }
            )

    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=False,
        checkpoint_per_symbol=True,
        checkpoint_interval_symbols=3,
        codes=["000001", "000002", "000003"],
        universe="custom",
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
    )
    monkeypatch.setattr(loader, "_build_fetcher", lambda: FakeFetcher())
    original_persist = loader._persist_checkpoint

    def record_persist(cache_path, frame, *, code, index, total):
        writes.append((index, code))
        original_persist(
            cache_path,
            frame,
            code=code,
            index=index,
            total=total,
        )

    monkeypatch.setattr(loader, "_persist_checkpoint", record_persist)

    result = loader.load_prices("2024-01-01", "2024-01-31")

    assert writes == [(2, "000002")]
    assert set(result["code"]) == {"000001", "000002"}
    persisted = pd.read_parquet(cache)
    assert set(persisted["code"]) == {"000001", "000002"}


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


def test_daily_coverage_resume_fills_missing_universe_before_finalize(
    tmp_path,
):
    cache = tmp_path / "prices.parquet"
    existing = pd.DataFrame(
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
            "price_source": ["fake"],
            "fallback_sources": [""],
        }
    )
    existing.to_parquet(cache, index=False)
    delta = existing.assign(code="000001", close=5.0)
    loader = RealDataLoader(
        cache_path=cache,
        use_cache_if_exists=True,
        incremental_update=False,
        checkpoint_per_symbol=False,
        bar_frequency="d",
        codes=["600519", "000001"],
        universe="custom",
        sources=["fake"],
        enrich_financials=False,
        enrich_industry=False,
        rehydrate_cache_metadata=False,
        coverage_manifest_enabled=True,
    )

    with patch.object(
        RealDataLoader,
        "_fetch_and_build",
        return_value=delta,
    ) as mocked:
        out = loader.load_prices("2024-01-01", "2024-01-03")

    assert set(out["code"]) == {"600519", "000001"}
    assert mocked.call_args.args[0] == ["000001"]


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


def test_multi_source_preserves_native_status_columns():
    source = MagicMock()
    source.name = "native"
    source.fetch_daily.return_value = pd.DataFrame(
        {
            "date": ["2024-01-02"],
            "code": ["600519"],
            "open": [10.0],
            "high": [10.0],
            "low": [10.0],
            "close": [10.0],
            "volume": [0],
            "amount": [0.0],
            "is_suspended": [True],
            "is_st": [True],
        }
    )
    fetcher = MultiSourceFetcher(
        [source],
        sleep_range=(0.0, 0.0),
        supplement_missing_dates=False,
    )

    out = fetcher.fetch_daily("600519", "2024-01-02", "2024-01-02")

    assert bool(out.iloc[0]["is_suspended"])
    assert bool(out.iloc[0]["is_st"])
    assert out.iloc[0]["status_source"] == "native"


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
            "is_suspended": [True],
            "is_st": [True],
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
    assert out["is_suspended"].fillna(False).tolist() == [False, True]
    assert out["is_st"].fillna(False).tolist() == [False, True]
    assert out["status_source"].tolist() == ["", "fallback"]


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
                "status_source": ["fake"],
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
    assert out["status_source"].tolist() == ["fake"]
    checkpoint = pd.read_parquet(cache)
    assert checkpoint["status_source"].tolist() == ["fake"]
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
