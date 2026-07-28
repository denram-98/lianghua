"""仿真持仓状态机测试。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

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
from quant.paper.replay import (
    replay_hold_review_strategy,
    replay_paper_portfolio,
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


def _two_day_execution_prices(
    *,
    suspended_a: bool = False,
    execute_open_a: float = 10.0,
) -> pd.DataFrame:
    dates = pd.to_datetime(["2024-01-02", "2024-01-03"])
    return pd.DataFrame(
        {
            "date": [dates[0], dates[0], dates[1], dates[1]],
            "code": ["000001", "000002", "000001", "000002"],
            "open": [10.0, 10.0, execute_open_a, 10.0],
            "close": [10.0, 10.0, execute_open_a, 10.0],
            "is_suspended": [False, False, suspended_a, False],
            "is_st": [False, False, False, False],
        }
    )


def test_blocked_holding_keeps_exact_share_count():
    prices = _two_day_execution_prices(suspended_a=True)
    execute_date = pd.Timestamp("2024-01-03")
    targets = pd.DataFrame(
        {"date": [execute_date], "code": ["000002"], "weight": [1.0]}
    )
    state = PortfolioState(
        cash=100.0,
        nav=200.0,
        initial_nav=200.0,
        holdings={"000001": 10.0},
    )

    state, trades = apply_daily_rebalance(
        state,
        prices,
        targets,
        CostModel(commission=0, stamp_tax=0, slippage_bps=0),
    )

    assert state.holdings == {"000001": 10.0}
    assert state.cash == pytest.approx(100.0)
    blocked = trades[trades["code"] == "000001"]
    assert blocked.empty or (blocked["status"] == "blocked").all()


def test_missing_suspended_row_uses_last_close_and_keeps_shares():
    prices = _two_day_execution_prices()
    prices = prices[
        ~(
            (prices["date"] == pd.Timestamp("2024-01-03"))
            & (prices["code"] == "000001")
        )
    ]
    execute_date = pd.Timestamp("2024-01-03")
    targets = pd.DataFrame(
        {"date": [execute_date], "code": ["000002"], "weight": [1.0]}
    )
    state = PortfolioState(
        cash=100.0,
        nav=200.0,
        initial_nav=200.0,
        holdings={"000001": 10.0},
    )

    state, trades = apply_daily_rebalance(
        state,
        prices,
        targets,
        CostModel(commission=0, stamp_tax=0, slippage_bps=0),
    )

    assert state.holdings["000001"] == 10.0
    assert state.nav == pytest.approx(200.0)
    blocked = trades[trades["code"] == "000001"].iloc[0]
    assert blocked["status"] == "blocked"
    assert blocked["shares"] == 0.0
    assert blocked["block_reason"] == "data_error"
    assert blocked["open_verified"] is False or blocked["open_verified"] == False
    assert pd.isna(blocked["price"])
    assert blocked["valuation_price"] == pytest.approx(10.0)


def test_unverified_open_cannot_fill_planned_buy():
    prices = _two_day_execution_prices()
    execute_mask = prices["date"] == pd.Timestamp("2024-01-03")
    prices["open_verified"] = True
    prices["open_status"] = "verified"
    prices.loc[
        execute_mask & (prices["code"] == "000002"), "open_verified"
    ] = False
    prices.loc[
        execute_mask & (prices["code"] == "000002"), "open_status"
    ] = "source_conflict"
    targets = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-03")],
            "code": ["000002"],
            "weight": [1.0],
        }
    )
    state = PortfolioState(cash=100.0, nav=100.0, initial_nav=100.0)

    state, trades = apply_daily_rebalance(
        state,
        prices,
        targets,
        CostModel(commission=0, stamp_tax=0, slippage_bps=0),
    )

    assert state.holdings == {}
    assert state.cash == pytest.approx(100.0)
    blocked = trades.iloc[0]
    assert blocked["code"] == "000002"
    assert blocked["status"] == "blocked"
    assert blocked["block_reason"] == "source_conflict"
    assert not bool(blocked["open_verified"])
    assert pd.isna(blocked["price"])


@pytest.mark.parametrize(
    ("execute_open_a", "shares", "cash", "target_weight"),
    [
        (9.0, 10.0, 110.0, 0.0),   # 跌停时卖出请求被阻止
        (11.0, 5.0, 145.0, 1.0),   # 涨停时买入请求被阻止
    ],
)
def test_price_limit_block_keeps_exact_share_count(
    execute_open_a: float,
    shares: float,
    cash: float,
    target_weight: float,
):
    prices = _two_day_execution_prices(execute_open_a=execute_open_a)
    execute_date = pd.Timestamp("2024-01-03")
    if target_weight > 0:
        targets = pd.DataFrame(
            {"date": [execute_date], "code": ["000001"], "weight": [target_weight]}
        )
    else:
        targets = pd.DataFrame(
            {"date": [execute_date], "code": ["000002"], "weight": [1.0]}
        )
    state = PortfolioState(
        cash=cash,
        nav=200.0,
        initial_nav=200.0,
        holdings={"000001": shares},
    )

    state, trades = apply_daily_rebalance(
        state,
        prices,
        targets,
        CostModel(commission=0, stamp_tax=0, slippage_bps=0),
    )

    assert state.holdings["000001"] == shares
    if target_weight == 0:
        assert set(state.holdings) == {"000001"}
    blocked = trades[trades["code"] == "000001"]
    assert len(blocked) == 1
    assert blocked.iloc[0]["status"] == "blocked"
    assert blocked.iloc[0]["shares"] == 0.0


def test_rebalance_preserves_cash_holdings_nav_identity_with_costs():
    prices = _two_day_execution_prices()
    execute_date = pd.Timestamp("2024-01-03")
    targets = pd.DataFrame(
        {
            "date": [execute_date, execute_date],
            "code": ["000001", "000002"],
            "weight": [0.25, 0.75],
        }
    )
    state = PortfolioState(
        cash=500.0,
        nav=1000.0,
        initial_nav=1000.0,
        holdings={"000001": 50.0},
    )
    before_value = state.cash + state.holdings["000001"] * 10.0

    state, trades = apply_daily_rebalance(
        state,
        prices,
        targets,
        CostModel(commission=0.001, stamp_tax=0.001, slippage_bps=0),
    )

    holdings_value = sum(shares * 10.0 for shares in state.holdings.values())
    trade_cost = float(trades["cost"].sum())
    assert state.nav == pytest.approx(state.cash + holdings_value)
    assert before_value == pytest.approx(state.cash + holdings_value + trade_cost)
    assert state.cash >= 0


def test_historical_paper_replay_checks_every_day_conservation():
    dates = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    prices = pd.DataFrame(
        {
            "date": [d for d in dates for _ in range(2)],
            "code": ["000001", "000002"] * 3,
            "open": [10.0, 20.0, 10.0, 20.0, 11.0, 19.0],
            "close": [10.0, 20.0, 10.5, 19.5, 11.0, 19.0],
            "is_suspended": [False] * 6,
            "is_st": [False] * 6,
        }
    )
    targets = pd.DataFrame(
        {
            "date": [dates[0], dates[0]],
            "code": ["000001", "000002"],
            "weight": [0.5, 0.5],
        }
    )

    result = replay_paper_portfolio(
        prices,
        targets,
        CostModel(commission=0.001, stamp_tax=0.001, slippage_bps=0),
        initial_cash=1000.0,
    )

    assert len(result.ledger) == 3
    assert result.trades["execute_date"].eq("2024-01-03").all()
    assert result.trades["signal_date"].eq("2024-01-02").all()
    assert result.ledger["conservation_error"].abs().max() <= 1e-10
    assert (
        result.ledger["nav"]
        - result.ledger["cash"]
        - result.ledger["holdings_value"]
    ).abs().max() <= 1e-10


def test_historical_replay_carries_last_close_for_missing_suspended_holding():
    dates = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    prices = pd.DataFrame(
        {
            "date": [dates[0], dates[0], dates[1], dates[1], dates[2]],
            "code": ["000001", "000002", "000001", "000002", "000002"],
            "open": [10.0, 20.0, 10.0, 20.0, 20.0],
            "close": [10.0, 20.0, 10.0, 20.0, 20.0],
            "is_suspended": [False] * 5,
            "is_st": [False] * 5,
        }
    )
    targets = pd.DataFrame(
        {"date": [dates[0]], "code": ["000001"], "weight": [1.0]}
    )

    result = replay_paper_portfolio(
        prices,
        targets,
        CostModel(commission=0, stamp_tax=0, slippage_bps=0),
        initial_cash=1000.0,
    )

    final = result.ledger.iloc[-1]
    assert final["stale_price_holdings"] == 1
    assert final["nav"] == pytest.approx(1000.0)
    assert final["conservation_error"] == pytest.approx(0.0)


def test_stateful_hold_review_uses_filled_holdings_for_next_review():
    dates = pd.to_datetime(
        ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
    )
    codes = ["A", "B", "C"]
    rows = []
    for dt in dates:
        for code in codes:
            open_px = 9.0 if dt == dates[2] and code == "A" else 10.0
            close_px = 9.0 if dt >= dates[2] and code == "A" else 10.0
            rows.append(
                {
                    "date": dt,
                    "code": code,
                    "open": open_px,
                    "close": close_px,
                    "is_suspended": False,
                    "is_st": False,
                    "tradeable": True,
                    "industry": code,
                }
            )
    prices = pd.DataFrame(rows)
    score_map = {
        dates[0]: {"A": 3.0, "B": 2.0, "C": 1.0},
        dates[1]: {"B": 3.0, "C": 2.0, "A": 1.0},
        dates[2]: {"C": 3.0, "A": 2.0, "B": 1.0},
    }
    signals = pd.DataFrame(
        [
            {"date": dt, "code": code, "score": score}
            for dt, by_code in score_map.items()
            for code, score in by_code.items()
        ]
    )

    replay = replay_hold_review_strategy(
        prices,
        signals,
        CostModel(commission=0, stamp_tax=0, slippage_bps=0),
        n_holdings=1,
        hold_buffer=1,
        initial_cash=100.0,
    )

    blocked = replay.result.trades[
        (replay.result.trades["execute_date"] == "2024-01-04")
        & (replay.result.trades["code"] == "A")
    ]
    assert len(blocked) == 1
    assert blocked.iloc[0]["status"] == "blocked"
    assert blocked.iloc[0]["block_reason"] == "limit_down"

    next_review = replay.target_weights[
        replay.target_weights["signal_date"] == dates[2]
    ]
    assert set(next_review["code"]) == {"A"}
    assert bool(next_review.iloc[0]["was_held"])
    assert set(replay.state.holdings) == {"A"}
    assert replay.result.metadata["execution_mode"] == "stateful_hold_review"
    assert replay.ledger["conservation_error"].abs().max() <= 1e-10
