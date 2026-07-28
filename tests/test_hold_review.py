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


def test_hold_review_explains_buffered_holding():
    prices = _mini_prices()
    signals = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-03")] * 3,
            "code": ["A", "B", "C"],
            "score": [3.0, 2.0, 1.0],
            "mom": [3.0, 2.0, 0.0],
            "low_vol": [0.0, 1.0, 0.0],
            "value": [0.0, 0.0, 5.0],
        }
    )
    out = hold_review_weights_for_date(
        prices,
        signals,
        pd.Timestamp("2024-01-03"),
        previous_codes={"C"},
        n_holdings=2,
        hold_buffer=1,
        factor_weights={"mom": 0.4, "low_vol": 0.4, "value": 0.2},
    ).set_index("code")

    assert out.loc["C", "rank"] == 3
    assert bool(out.loc["C", "was_held"]) is True
    assert "继续持有" in out.loc["C", "reason"]
    assert "仍在保留范围内" in out.loc["C", "reason"]
    assert "财务贡献最大" in out.loc["C", "reason"]
    assert out.loc["C", "financial_score"] == 5.0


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


def test_ten_holdings_are_kept_until_rank_fifty():
    dt = pd.Timestamp("2024-01-02")
    codes = [f"S{i:02d}" for i in range(1, 61)]
    prices = pd.DataFrame(
        {
            "date": [dt] * 60,
            "code": codes,
            "open": [10.0] * 60,
            "close": [10.0] * 60,
            "tradeable": [True] * 60,
            "industry": codes,
        }
    )
    signals = pd.DataFrame(
        {
            "date": [dt] * 60,
            "code": codes,
            "score": list(reversed(range(1, 61))),
        }
    )

    out = hold_review_weights_for_date(
        prices,
        signals,
        dt,
        previous_codes={"S50", "S51"},
        n_holdings=10,
        hold_buffer=40,
    )

    selected = set(out["code"])
    assert len(selected) == 10
    assert "S50" in selected
    assert "S51" not in selected
