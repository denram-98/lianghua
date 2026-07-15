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
