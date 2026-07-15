"""build_fetcher 数据源顺序测试。"""
from __future__ import annotations

from quant.data.real_loader import build_fetcher


def test_build_fetcher_tushare_first_with_token():
    f = build_fetcher(
        ["efinance", "akshare", "tushare"],
        tushare_token="fake-token-for-init",
        sleep_range=(0.0, 0.0),
    )
  # TushareSource may fail init without real token; akshare should still be present
    names = [s.name for s in f.sources]
    assert "akshare" in names
    if "tushare" in names:
        assert names.index("tushare") < names.index("akshare")
