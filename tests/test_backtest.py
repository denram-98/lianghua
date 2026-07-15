"""回测引擎正确性测试。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.backtest import BacktestEngine, CostModel
from quant.data import build_universe, clean_prices


def _prepared(prices: pd.DataFrame) -> pd.DataFrame:
    return build_universe(clean_prices(prices), min_amount=0, min_history_days=5)


def test_empty_weights_nav_constant(mock_prices):
    prices = _prepared(mock_prices)
    engine = BacktestEngine(cost_model=CostModel(commission=0, stamp_tax=0, slippage_bps=0))
    result = engine.run(prices, pd.DataFrame(columns=["date", "code", "weight"]))
    assert np.allclose(result.nav.values, 1.0)


def test_full_position_one_stock(mock_prices):
    prices = _prepared(mock_prices)
    code = prices["code"].iloc[0]
    dt = sorted(prices["date"].unique())[0]
    tw = pd.DataFrame({"date": [dt], "code": [code], "weight": [1.0]})
    result = BacktestEngine(cost_model=CostModel(commission=0, stamp_tax=0, slippage_bps=0)).run(prices, tw)
    assert np.isfinite(result.nav.iloc[-1])
    assert result.weights[code].iloc[-1] > 0


def test_cost_reduces_nav(mock_prices):
    prices = _prepared(mock_prices)
    code = prices["code"].iloc[0]
    dates = sorted(prices["date"].unique())
    tw = pd.DataFrame({"date": [dates[0], dates[len(dates)//2]], "code": [code, code], "weight": [1.0, 1.0]})
    nav_no = BacktestEngine(cost_model=CostModel(commission=0, stamp_tax=0, slippage_bps=0)).run(prices, tw).nav.iloc[-1]
    nav_yes = BacktestEngine(cost_model=CostModel(commission=5e-4, stamp_tax=1e-3, slippage_bps=30)).run(prices, tw).nav.iloc[-1]
    assert nav_yes <= nav_no + 1e-9