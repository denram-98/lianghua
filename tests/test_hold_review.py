"""持有审查权重逻辑测试。"""
from __future__ import annotations

import pandas as pd

from quant.features.portfolio_construction.hold_review import (
    hold_review_weights_for_date,
    signals_to_hold_review_weights,
)


def _mini_prices() -> pd.DataFrame:
    rows = []
    for dt in ["2024-01-02", "2024-01-03"]:
        for code, tradeable in [("A", True), ("B", True), ("C", True)]:
            rows.append(
                {
                    "date": pd.Timestamp(dt),
                    "code": code,
                    "open": 10.0,
                    "close": 10.0,
                    "tradeable": tradeable,
                    "industry": "X",
                }
            )
    return pd.DataFrame(rows)


def test_hold_review_keeps_strong_holding():
    prices = _mini_prices()
    signals = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-03")] * 3,
            "code": ["A", "B", "C"],
            "score": [3.0, 2.0, 1.0],
        }
    )
    out = hold_review_weights_for_date(
        prices,
        signals,
        pd.Timestamp("2024-01-03"),
        previous_codes={"C"},
        n_holdings=2,
        hold_buffer=0,
    )
    codes = set(out["code"])
    assert "C" not in codes
    assert codes == {"A", "B"}


def test_hold_review_buffer_delays_sell():
    prices = _mini_prices()
    signals = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-03")] * 3,
            "code": ["A", "B", "C"],
            "score": [3.0, 2.0, 1.0],
        }
    )
    out = hold_review_weights_for_date(
        prices,
        signals,
        pd.Timestamp("2024-01-03"),
        previous_codes={"C"},
        n_holdings=2,
        hold_buffer=1,
    )
    assert set(out["code"]) == {"A", "C"}


def test_sequential_hold_review_changes_slowly():
    prices = _mini_prices()
    signals = pd.DataFrame(
        [
            {"date": pd.Timestamp("2024-01-02"), "code": "A", "score": 3.0},
            {"date": pd.Timestamp("2024-01-02"), "code": "B", "score": 2.0},
            {"date": pd.Timestamp("2024-01-02"), "code": "C", "score": 1.0},
            {"date": pd.Timestamp("2024-01-03"), "code": "A", "score": 3.0},
            {"date": pd.Timestamp("2024-01-03"), "code": "C", "score": 2.0},
            {"date": pd.Timestamp("2024-01-03"), "code": "B", "score": 1.0},
        ]
    )
    out = signals_to_hold_review_weights(
        prices, signals, n_holdings=2, hold_buffer=0
    )
    day2 = set(out[out["date"] == pd.Timestamp("2024-01-02")]["code"])
    day3 = set(out[out["date"] == pd.Timestamp("2024-01-03")]["code"])
    assert day2 == {"A", "B"}
    assert day3 == {"A", "C"}
