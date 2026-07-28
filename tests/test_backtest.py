"""回测引擎正确性测试。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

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


def test_signal_executes_next_open_and_earns_open_to_close():
    dates = pd.to_datetime(["2024-01-02", "2024-01-03"])
    prices = pd.DataFrame(
        {
            "date": dates,
            "code": ["600519", "600519"],
            "open": [100.0, 50.0],
            "close": [100.0, 55.0],
            "is_suspended": [False, False],
            "is_st": [False, False],
        }
    )
    weights = pd.DataFrame(
        {"date": [dates[0]], "code": ["600519"], "weight": [1.0]}
    )
    engine = BacktestEngine(
        cost_model=CostModel(commission=0, stamp_tax=0, slippage_bps=0)
    )

    result = engine.run(prices, weights)

    assert result.nav.loc[dates[0]] == pytest.approx(1.0)
    assert result.nav.loc[dates[1]] == pytest.approx(1.1)
    assert result.trades.iloc[0]["execute_date"] == dates[1]


def test_trade_cost_is_charged_on_execute_date():
    dates = pd.to_datetime(["2024-01-02", "2024-01-03"])
    prices = pd.DataFrame(
        {
            "date": dates,
            "code": ["600519", "600519"],
            "open": [100.0, 100.0],
            "close": [100.0, 100.0],
            "is_suspended": [False, False],
            "is_st": [False, False],
        }
    )
    weights = pd.DataFrame(
        {"date": [dates[0]], "code": ["600519"], "weight": [1.0]}
    )
    engine = BacktestEngine(
        cost_model=CostModel(commission=0.01, stamp_tax=0, slippage_bps=0)
    )

    result = engine.run(prices, weights)

    assert result.nav.loc[dates[0]] == pytest.approx(1.0)
    assert result.cost.loc[dates[0]] == 0.0
    assert result.cost.loc[dates[1]] > 0.0
