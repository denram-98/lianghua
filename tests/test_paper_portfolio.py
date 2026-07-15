"""仿真持仓状态机测试。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from quant.backtest import CostModel
from quant.paper.portfolio import (
    PortfolioState,
    append_nav_history,
    apply_daily_rebalance,
    ensure_today_open_nav,
    load_state,
    mark_to_market,
    refresh_open_nav_from_prices,
    save_state,
)


def test_load_save_state_roundtrip(tmp_path: Path):
    p = tmp_path / "state.json"
    state = PortfolioState(nav=1.1, cash=0.1, holdings={"600519": 10.0})
    save_state(p, state)
    loaded = load_state(p)
    assert loaded.nav == 1.1
    assert loaded.holdings["600519"] == 10.0


def test_apply_rebalance_same_day_open_execution(mock_prices):
    prices = mock_prices.copy()
    prices["tradeable"] = True
    dates = sorted(prices["date"].unique())
    decision_dt = dates[10]
    code = prices["code"].iloc[0]
    tw = pd.DataFrame({"date": [decision_dt], "code": [code], "weight": [1.0]})

    state = PortfolioState(cash=1.0, nav=1.0)
    cost = CostModel(commission=0, stamp_tax=0, slippage_bps=0)
    state, trades = apply_daily_rebalance(state, prices, tw, cost)

    decision_key = pd.Timestamp(decision_dt).strftime("%Y-%m-%d")
    assert state.last_signal_date == decision_key
    assert state.last_execute_date == decision_key
    if not trades.empty:
        assert trades["execute_date"].iloc[0] == decision_key
        assert trades["signal_date"].iloc[0] == decision_key


def test_apply_rebalance_produces_trades(mock_prices):
    prices = mock_prices.copy()
    prices["tradeable"] = True
    dates = sorted(prices["date"].unique())
    signal_dt = dates[10]
    code = prices["code"].iloc[0]
    tw = pd.DataFrame({"date": [signal_dt], "code": [code], "weight": [1.0]})

    state = PortfolioState(cash=1.0, nav=1.0)
    cost = CostModel(commission=0, stamp_tax=0, slippage_bps=0)
    state, trades = apply_daily_rebalance(state, prices, tw, cost)

    assert state.last_signal_date == pd.Timestamp(signal_dt).strftime("%Y-%m-%d")
    assert len(state.holdings) >= 1
    if not trades.empty:
        assert "status" in trades.columns


def test_refresh_open_nav_from_prices(mock_prices):
    prices = mock_prices.copy()
    dates = sorted(prices["date"].unique())
    code = prices["code"].iloc[0]
    dt = dates[5]
    open_px = float(
        prices[(prices["date"] == dt) & (prices["code"] == code)].iloc[0]["open"]
    )
    state = PortfolioState(cash=0.0, holdings={code: 2.0})
    state, ok = refresh_open_nav_from_prices(state, prices, dt)
    assert ok
    assert state.open_nav_date == pd.Timestamp(dt).strftime("%Y-%m-%d")
    assert abs(state.open_nav - open_px * 2.0) < 1e-6

    state2, ok2 = refresh_open_nav_from_prices(state, prices, dt)
    assert not ok2
    assert state2.open_nav == state.open_nav


def test_ensure_today_open_nav_from_quotes():
    from quant.data.realtime import RealtimeQuote

    today = "2026-06-09"
    state = PortfolioState(
        cash=0.0,
        holdings={"600519": 10.0},
        open_nav_date="2026-06-08",
        open_nav=1.0,
    )
    quotes = {
        "600519": RealtimeQuote(
            code="600519",
            source="test",
            open_price=100.0,
            price=101.0,
        )
    }
    state, ok = ensure_today_open_nav(state, today, quotes=quotes)
    assert ok
    assert state.open_nav_date == today
    assert abs(state.open_nav - 1000.0) < 1e-6


def test_append_nav_history_normalizes_mixed_dates(tmp_path: Path):
    path = tmp_path / "nav_history.csv"
    path.write_text("date,nav\n2026-06-08 00:00:00,1.0\n", encoding="utf-8")
    append_nav_history(path, "2026-06-09", 1.03)
    hist = pd.read_csv(path)
    assert list(hist["date"]) == ["2026-06-08", "2026-06-09"]


def test_mark_to_market_updates_nav(mock_prices):
    prices = mock_prices.copy()
    dates = sorted(prices["date"].unique())
    code = prices["code"].iloc[0]
    dt = dates[5]
    px = prices[(prices["date"] == dt) & (prices["code"] == code)].iloc[0]["close"]
    state = PortfolioState(cash=0.0, holdings={code: 1.0})
    state = mark_to_market(state, prices, dt)
    assert abs(state.nav - float(px)) < 1e-6
