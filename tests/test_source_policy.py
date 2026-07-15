"""数据源优先级策略测试。"""
from __future__ import annotations

from quant.data.source_policy import (
    normalize_daily_sources,
    normalize_realtime_priority,
)


def test_normalize_daily_sources_order():
    out = normalize_daily_sources(
        ["efinance", "tushare", "akshare"],
        tushare_token="fake",
        ensure_akshare_backup=True,
    )
    assert out == ["tushare", "akshare", "efinance"]


def test_normalize_daily_sources_baostock_before_akshare():
    out = normalize_daily_sources(
        ["akshare", "baostock"],
        tushare_token=None,
        ensure_akshare_backup=False,
    )
    assert out == ["baostock", "akshare"]


def test_normalize_daily_sources_without_token():
    out = normalize_daily_sources(
        ["tushare", "akshare"],
        tushare_token=None,
        ensure_akshare_backup=True,
    )
    assert out[0] == "akshare"
    assert "tushare" not in out


def test_normalize_realtime_without_token():
    out = normalize_realtime_priority("tushare,akshare_em,tencent", tushare_token=None)
    assert "tushare" not in out
    assert "akshare_em" in out
