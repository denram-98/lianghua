"""BaoStock 数据源测试。"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd

from quant.data.codes import to_baostock_code
from quant.data.fetchers.baostock_source import BaostockSource
from quant.data.real_loader import build_fetcher
from quant.data.source_policy import normalize_daily_sources


def test_to_baostock_code():
    assert to_baostock_code("600519") == "sh.600519"
    assert to_baostock_code("000001") == "sz.000001"


def test_normalize_daily_sources_baostock_only():
    out = normalize_daily_sources(
        ["baostock"],
        tushare_token=None,
        ensure_akshare_backup=False,
    )
    assert out == ["baostock"]


def test_build_fetcher_baostock():
    f = build_fetcher(["baostock"], ensure_akshare_backup=False)
    assert [s.name for s in f.sources] == ["baostock"]


def test_parse_baostock_compact_datetime_time():
    from quant.data.fetchers.baostock_source import _parse_one_bar_time

    day = pd.Timestamp("2020-01-02")
    ts = _parse_one_bar_time(day, "20200102093500000")
    assert ts.hour == 9
    assert ts.minute == 35


@patch("quant.data.fetchers.baostock_source._ensure_login")
def test_baostock_fetch_daily(mock_login):
    _run_baostock_fetch_test(mock_login, frequency="d", include_time=False)


@patch("quant.data.fetchers.baostock_source._ensure_login")
def test_baostock_fetch_5min(mock_login):
    _run_baostock_fetch_test(mock_login, frequency="5", include_time=True)


def _run_baostock_fetch_test(mock_login, *, frequency: str, include_time: bool):
    mock_login.return_value = None

    class FakeResult:
        error_code = "0"
        error_msg = ""
        fields = (
            [
                "date",
                "time",
                "code",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "amount",
                "adjustflag",
            ]
            if include_time
            else [
                "date",
                "code",
                "open",
                "high",
                "low",
                "close",
                "preclose",
                "volume",
                "amount",
                "adjustflag",
                "turn",
                "tradestatus",
                "pctChg",
                "isST",
            ]
        )
        _rows = (
            [
                [
                    "2024-01-02",
                    "093500000",
                    "sh.600519",
                    "10.0",
                    "10.5",
                    "9.8",
                    "10.2",
                    "1000",
                    "10200",
                    "2",
                ]
            ]
            if include_time
            else [
                [
                    "2024-01-02",
                    "sh.600519",
                    "10.0",
                    "10.5",
                    "9.8",
                    "10.2",
                    "10.0",
                    "1000",
                    "10200",
                    "2",
                    "0.1",
                    "1",
                    "2.0",
                    "0",
                ]
            ]
        )
        _idx = 0

        def next(self):
            if self._idx < len(self._rows):
                self._idx += 1
                return True
            return False

        def get_row_data(self):
            return self._rows[self._idx - 1]

    fake_bs = MagicMock()
    fake_bs.query_history_k_data_plus.return_value = FakeResult()

    with patch.dict("sys.modules", {"baostock": fake_bs}):
        src = BaostockSource(frequency=frequency)
        df = src.fetch_daily("600519", "2024-01-01", "2024-01-10")

    assert len(df) == 1
    assert df.iloc[0]["code"] == "600519"
    assert df.iloc[0]["close"] == 10.2
    if include_time:
        assert df.iloc[0]["date"].hour == 9
        assert df.iloc[0]["date"].minute == 35
    fake_bs.query_history_k_data_plus.assert_called_once()
    call_kwargs = fake_bs.query_history_k_data_plus.call_args.kwargs
    assert call_kwargs["adjustflag"] == "2"
    assert call_kwargs["frequency"] == frequency
