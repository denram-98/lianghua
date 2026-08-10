"""BaoStock 数据源测试。"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd

from quant.data.codes import to_baostock_code
from quant.data.fetchers.baostock_source import (
    BaostockSource,
    _is_retryable_error,
)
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


def test_baostock_session_expiry_is_retryable():
    assert _is_retryable_error("用户未登录")
    assert _is_retryable_error("login expired")


@patch("quant.data.fetchers.baostock_source.time.sleep")
@patch("quant.data.fetchers.baostock_source._reset_login")
@patch("quant.data.fetchers.baostock_source._ensure_login")
def test_baostock_discards_partial_stream_and_retries_whole_symbol(
    mock_login,
    mock_reset,
    mock_sleep,
):
    del mock_login, mock_sleep
    fields = [
        "date", "code", "open", "high", "low", "close", "preclose",
        "volume", "amount", "adjustflag", "turn", "tradestatus",
        "pctChg", "isST",
    ]
    row1 = [
        "2024-01-02", "sh.600519", "10", "11", "9", "10", "9",
        "100", "1000", "2", "1", "1", "1", "0",
    ]
    row2 = [
        "2024-01-03", "sh.600519", "11", "12", "10", "11", "10",
        "100", "1100", "2", "1", "1", "1", "0",
    ]

    class FakeResult:
        def __init__(self, rows, *, expire_after_first=False):
            self.error_code = "0"
            self.error_msg = ""
            self.fields = fields
            self.rows = rows
            self.index = 0
            self.expire_after_first = expire_after_first

        def next(self):
            if self.expire_after_first and self.index == 1:
                self.error_code = "10002007"
                self.error_msg = "用户未登录"
                return False
            if self.index < len(self.rows):
                self.index += 1
                return True
            return False

        def get_row_data(self):
            return self.rows[self.index - 1]

    fake_bs = MagicMock()
    fake_bs.query_history_k_data_plus.side_effect = [
        FakeResult([row1, row2], expire_after_first=True),
        FakeResult([row1, row2]),
    ]
    with patch.dict("sys.modules", {"baostock": fake_bs}):
        frame = BaostockSource().fetch_daily(
            "600519", "2024-01-01", "2024-01-10"
        )

    assert frame["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
    ]
    assert fake_bs.query_history_k_data_plus.call_count == 2
    mock_reset.assert_called_once()


def test_baostock_daily_preserves_native_st_and_suspension_evidence():
    raw = pd.DataFrame(
        {
            "date": ["2024-01-02", "2024-01-03"],
            "code": ["sh.600519", "sh.600519"],
            "open": ["10", ""],
            "high": ["11", ""],
            "low": ["9", ""],
            "close": ["10", ""],
            "preclose": ["9.8", "10"],
            "volume": ["100", ""],
            "amount": ["1000", ""],
            "tradestatus": ["1", "0"],
            "isST": ["1", "0"],
        }
    )

    frame = BaostockSource()._normalize(raw, "600519")

    assert bool(frame.iloc[0]["is_st"])
    assert not bool(frame.iloc[0]["is_suspended"])
    suspended = frame.iloc[1]
    assert bool(suspended["is_suspended"])
    assert suspended["close"] == 10.0
    assert suspended["open"] == 10.0
    assert suspended["volume"] == 0.0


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
