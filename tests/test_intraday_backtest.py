"""日内回测与策略测试。"""
from __future__ import annotations

import pandas as pd

from quant.backtest import CostModel
from quant.backtest.intraday_engine import IntradayBacktestEngine
from quant.strategies.intraday_momentum import IntradayMomentumStrategy


def _make_intraday_prices() -> pd.DataFrame:
    rows = []
    sessions = [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    codes = ["600519", "000001"]
    for session in sessions:
        for i in range(6):
            ts = session + pd.Timedelta(minutes=35 + 5 * i)
            for j, code in enumerate(codes):
                px = 10.0 + i * 0.1 + j
                rows.append(
                    {
                        "date": ts,
                        "code": code,
                        "open": px,
                        "high": px + 0.05,
                        "low": px - 0.05,
                        "close": px + 0.02,
                        "volume": 1000,
                        "amount": px * 1000,
                        "adj_factor": 1.0,
                        "is_suspended": False,
                        "is_st": False,
                        "industry": "TEST",
                        "tradeable": True,
                    }
                )
    return pd.DataFrame(rows)


def test_intraday_engine_executes_next_bar():
    prices = _make_intraday_prices()
    signal_ts = prices["date"].unique()[2]
    tw = pd.DataFrame(
        {
            "date": [signal_ts],
            "code": ["600519"],
            "weight": [1.0],
        }
    )
    engine = IntradayBacktestEngine(
        cost_model=CostModel(commission=0, stamp_tax=0, slippage_bps=0),
        flat_at_close=False,
    )
    result = engine.run(prices, tw)
    assert result.nav.iloc[-1] > 1.0
    assert result.metadata["mode"] == "intraday"
    assert not result.trades.empty


def test_intraday_engine_flat_at_close():
    prices = _make_intraday_prices()
    signal_ts = prices["date"].unique()[1]
    tw = pd.DataFrame({"date": [signal_ts], "code": ["600519"], "weight": [1.0]})
    engine = IntradayBacktestEngine(
        cost_model=CostModel(commission=0, stamp_tax=0, slippage_bps=0),
        flat_at_close=True,
    )
    result = engine.run(prices, tw)
    flat_trades = result.trades[result.trades["kind"] == "flat_close"]
    assert not flat_trades.empty


def test_intraday_momentum_generates_signals():
    prices = _make_intraday_prices()
    strat = IntradayMomentumStrategy(
        n_holdings=1,
        lookback_bars=2,
        rebalance_bars=2,
        min_session_bars=3,
    )
    signals = strat.generate_signals(prices)
    assert not signals.empty
    assert "mom" in signals.columns
