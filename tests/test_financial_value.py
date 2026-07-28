"""财务价值因子测试。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.data import clean_prices
from quant.factors import financial_value, inverse_pe_proxy


def _prices_with_financials(mock_prices: pd.DataFrame) -> pd.DataFrame:
    df = mock_prices.copy()
    rng = np.random.default_rng(11)
    df["roe"] = rng.uniform(5, 20, len(df))
    df["net_margin"] = rng.uniform(2, 15, len(df))
    df["roa"] = rng.uniform(1, 10, len(df))
    df["profit_yoy"] = rng.uniform(-10, 40, len(df))
    df["revenue_yoy"] = rng.uniform(-5, 30, len(df))
    return df


def test_financial_value_uses_financial_columns(mock_prices):
    prices = clean_prices(_prices_with_financials(mock_prices))
    out = financial_value(prices, fallback_to_proxy=False)
    assert {"date", "code", "value"}.issubset(out.columns)
    assert out["value"].notna().any()


def test_financial_value_higher_roe_scores_higher(mock_prices):
    prices = clean_prices(_prices_with_financials(mock_prices))
    dt = prices["date"].max()
    day = prices[prices["date"] == dt].copy()
    day["roe"] = 10.0
    day.loc[day["code"] == "600519", "roe"] = 5.0
    day.loc[day["code"] == "000001", "roe"] = 25.0
    day["net_margin"] = 10.0
    day["roa"] = 5.0
    day["profit_yoy"] = 0.0
    day["revenue_yoy"] = 0.0
    out = financial_value(
        day,
        metric_weights={"roe": 1.0},
        fallback_to_proxy=False,
    )
    scores = out.set_index("code")["value"]
    assert scores["000001"] > scores["600519"]


def test_financial_value_fallback_without_columns(mock_prices):
    prices = clean_prices(mock_prices)
    proxy = inverse_pe_proxy(prices)
    out = financial_value(prices, fallback_to_proxy=True)
    assert len(out) == len(proxy)
    assert out["value"].notna().sum() > 0


def test_financial_value_does_not_turn_missing_metrics_into_zero(mock_prices):
    prices = clean_prices(_prices_with_financials(mock_prices))
    dt = prices["date"].max()
    day = prices[prices["date"] == dt].copy()
    target = day.index[0]
    day.loc[target, ["roe", "net_margin", "roa", "profit_yoy", "revenue_yoy"]] = np.nan

    out = financial_value(
        day,
        fallback_to_proxy=False,
        min_metrics_per_stock=3,
    )

    code = day.loc[target, "code"]
    assert out.loc[out["code"] == code, "value"].isna().all()
