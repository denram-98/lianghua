"""因子模块测试。"""
from __future__ import annotations

from quant.factors import momentum, volatility_quality, cross_section_zscore, compose_factors
from quant.data import clean_prices


def test_momentum_shape(mock_prices):
    prices = clean_prices(mock_prices)
    f = momentum(prices, lookback=30, skip=5)
    assert {"date", "code", "value"}.issubset(f.columns)
    assert len(f) == len(prices)


def test_volatility_quality_negative(mock_prices):
    prices = clean_prices(mock_prices)
    f = volatility_quality(prices, lookback=20)
    assert (f.dropna()["value"] <= 0).all()


def test_cross_section_zscore_zero_mean(mock_prices):
    prices = clean_prices(mock_prices)
    z = cross_section_zscore(momentum(prices, lookback=20, skip=1).rename(columns={"value": "mom"}), "mom")
    assert z.dropna(subset=["mom"]).groupby("date")["mom"].mean().abs().max() < 1e-2


def test_compose_factors_combines(mock_prices):
    prices = clean_prices(mock_prices)
    z1 = cross_section_zscore(momentum(prices, lookback=20, skip=1).rename(columns={"value": "mom"}), "mom")
    z2 = cross_section_zscore(volatility_quality(prices, lookback=20).rename(columns={"value": "lv"}), "lv")
    comp = compose_factors([z1, z2])
    assert "score" in comp.columns
    assert {"mom", "lv"}.issubset(comp.columns)