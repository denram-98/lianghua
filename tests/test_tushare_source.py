from unittest.mock import MagicMock, patch

import pandas as pd

from quant.data.fetchers.tushare_source import TushareSource, resolve_tushare_token
from quant.data.real_loader import build_fetcher


def test_resolve_token_from_env(monkeypatch):
    monkeypatch.setenv("TUSHARE_TOKEN", "abc123")
    assert resolve_tushare_token() == "abc123"
    assert resolve_tushare_token("explicit") == "explicit"


def test_build_fetcher_skips_tushare_without_token():
    f = build_fetcher(["tushare", "akshare"], tushare_token=None)
    names = [s.name for s in f.sources]
    assert "tushare" not in names
    assert "akshare" in names


@patch("tushare.pro_api")
@patch("tushare.set_token")
@patch("tushare.pro_bar")
def test_tushare_fetch_daily(mock_pro_bar, _set_token, _pro_api):
    mock_pro_bar.return_value = pd.DataFrame(
        {
            "trade_date": ["20240102"],
            "open": [10.0],
            "high": [10.5],
            "low": [9.8],
            "close": [10.2],
            "vol": [1000],
            "amount": [10200.0],
        }
    )
    src = TushareSource(token="fake-token")
    assert src.available
    df = src.fetch_daily("600519", "2024-01-01", "2024-01-10")
    assert len(df) == 1
    assert df.iloc[0]["code"] == "600519"
    assert df.iloc[0]["volume"] == 100_000
