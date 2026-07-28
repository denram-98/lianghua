from __future__ import annotations

from dataclasses import dataclass

from quant.data.realtime import RealtimeFetcherManager, RealtimeQuote


@dataclass
class _DummySource:
    name: str
    quote: RealtimeQuote | None = None
    fail: bool = False
    calls: int = 0

    def get_quote(self, code: str):
        self.calls += 1
        if self.fail:
            raise RuntimeError("fail")
        return self.quote


def test_realtime_fallback():
    bad = _DummySource(name="bad", fail=True)
    good = _DummySource(
        name="good",
        quote=RealtimeQuote(code="600519", source="good", price=10.0, volume=1000),
    )
    mgr = RealtimeFetcherManager([bad, good], quote_cache_ttl_seconds=0)
    q = mgr.get_quote("600519")
    assert q is not None
    assert q.source == "good"
    assert bad.calls == 1
    assert good.calls == 1


def test_realtime_supplement_fields():
    primary = _DummySource(
        name="primary",
        quote=RealtimeQuote(code="600519", source="primary", price=10.0, volume=1000),
    )
    fallback = _DummySource(
        name="fallback",
        quote=RealtimeQuote(
            code="600519",
            source="fallback",
            price=10.0,
            volume_ratio=1.5,
            turnover_rate=2.2,
        ),
    )
    mgr = RealtimeFetcherManager(
        [primary, fallback],
        supplement_missing_fields=True,
        supplement_max_sources=1,
        quote_cache_ttl_seconds=0,
    )
    q = mgr.get_quote("600519")
    assert q is not None
    assert q.volume_ratio == 1.5
    assert q.turnover_rate == 2.2


def test_realtime_circuit_breaker():
    bad = _DummySource(name="bad", fail=True)
    good = _DummySource(
        name="good",
        quote=RealtimeQuote(code="600519", source="good", price=10.0),
    )
    mgr = RealtimeFetcherManager(
        [bad, good],
        circuit_fail_threshold=1,
        circuit_cooldown_seconds=3600,
        quote_cache_ttl_seconds=0,
    )
    _ = mgr.get_quote("600519")
    _ = mgr.get_quote("000001")
    assert bad.calls == 1
    assert good.calls == 2


def test_realtime_cache():
    src = _DummySource(
        name="one",
        quote=RealtimeQuote(code="600519", source="one", price=10.0),
    )
    mgr = RealtimeFetcherManager([src], quote_cache_ttl_seconds=999)
    q1 = mgr.get_quote("600519")
    q2 = mgr.get_quote("600519")
    assert q1 is not None and q2 is not None
    assert src.calls == 1


def test_required_open_field_continues_to_fallback_source():
    primary = _DummySource(
        name="primary",
        quote=RealtimeQuote(code="600519", source="primary", price=10.2),
    )
    fallback = _DummySource(
        name="fallback",
        quote=RealtimeQuote(
            code="600519",
            source="fallback",
            price=10.2,
            open_price=10.0,
        ),
    )
    mgr = RealtimeFetcherManager(
        [primary, fallback],
        supplement_missing_fields=True,
        supplement_max_sources=1,
        quote_cache_ttl_seconds=0,
    )
    quote = mgr.get_quote("600519", required_fields={"open_price"})
    assert quote is not None
    assert quote.open_price == 10.0
    assert primary.calls == 1
    assert fallback.calls == 1


def test_open_quote_never_falls_back_to_current_price():
    source = _DummySource(
        name="current_only",
        quote=RealtimeQuote(
            code="600519",
            source="current_only",
            price=10.2,
            open_price=None,
            asof=__import__("pandas").Timestamp("2026-07-22 09:31:00"),
            market="SH",
        ),
    )
    result = RealtimeFetcherManager(
        [source], quote_cache_ttl_seconds=999
    ).get_open_quotes(["600519"], "2026-07-22")[0]
    assert result.open_price is None
    assert result.open_verified is False
    assert result.status == "data_error"


def test_open_quote_cross_source_confirmation():
    import pandas as pd

    first = _DummySource(
        name="tencent",
        quote=RealtimeQuote(
            code="600519",
            source="tencent",
            open_price=10.00,
            price=10.2,
            asof=pd.Timestamp("2026-07-22 09:31:01"),
            market="SH",
        ),
    )
    second = _DummySource(
        name="akshare_sina",
        quote=RealtimeQuote(
            code="600519",
            source="akshare_sina",
            open_price=10.01,
            price=10.2,
            asof=pd.Timestamp("2026-07-22 09:31:02"),
            market="SH",
        ),
    )
    result = RealtimeFetcherManager(
        [first, second], quote_cache_ttl_seconds=999
    ).get_open_quotes(
        ["600519"],
        "2026-07-22",
        min_confirmations=2,
        absolute_tolerance=0.01,
        relative_tolerance=0,
    )[0]
    assert result.status == "verified"
    assert result.open_verified is True
    assert result.open_price == 10.0
    assert result.price_source == "tencent"
    assert result.fallback_sources == ["akshare_sina"]


def test_open_quote_rejects_stale_and_conflicting_sources():
    import pandas as pd

    stale = _DummySource(
        name="stale",
        quote=RealtimeQuote(
            code="600519",
            source="stale",
            open_price=10.0,
            price=10.2,
            asof=pd.Timestamp("2026-07-21 15:00:00"),
            market="SH",
        ),
    )
    stale_result = RealtimeFetcherManager(
        [stale], quote_cache_ttl_seconds=0
    ).get_open_quotes(["600519"], "2026-07-22")[0]
    assert stale_result.status == "data_error"

    first = _DummySource(
        name="one",
        quote=RealtimeQuote(
            code="600519",
            source="one",
            open_price=10.0,
            price=10.2,
            asof=pd.Timestamp("2026-07-22 09:31:00"),
            market="SH",
        ),
    )
    second = _DummySource(
        name="two",
        quote=RealtimeQuote(
            code="600519",
            source="two",
            open_price=10.5,
            price=10.2,
            asof=pd.Timestamp("2026-07-22 09:31:01"),
            market="SH",
        ),
    )
    conflict = RealtimeFetcherManager(
        [first, second], quote_cache_ttl_seconds=0
    ).get_open_quotes(["600519"], "2026-07-22")[0]
    assert conflict.status == "source_conflict"
    assert conflict.open_price is None
