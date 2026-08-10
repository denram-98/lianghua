import pandas as pd

from quant.data.calendar import (
    decision_trading_day,
    latest_trading_day,
    previous_trading_day_before,
    signal_reference_trading_day,
)


def test_decision_trading_day_on_session_returns_same_day():
    ref = decision_trading_day("2026-06-10")
    assert ref == pd.Timestamp("2026-06-10")


def test_signal_reference_trading_day_on_session_returns_previous():
    ref = signal_reference_trading_day("2026-06-10")
    assert ref == pd.Timestamp("2026-06-09")


def test_previous_trading_day_before():
    prev = previous_trading_day_before("2026-06-10")
    assert prev == pd.Timestamp("2026-06-09")


def test_latest_trading_day_normalizes_intraday_timestamp():
    ref = latest_trading_day(pd.Timestamp("2026-06-10 17:28:00"))
    assert ref == pd.Timestamp("2026-06-10")
