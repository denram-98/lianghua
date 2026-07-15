from datetime import datetime

import pandas as pd

from quant.data.realtime import RealtimeQuote
from quant.features.ops_intraday import apply_intraday_rebalance, build_intraday_target_weights
from quant.paper.portfolio import PortfolioState


def _quote(code: str, price: float, open_price: float) -> RealtimeQuote:
    return RealtimeQuote(
        code=code,
        source="test",
        price=price,
        open_price=open_price,
        asof=pd.Timestamp("2026-06-26 10:00:00"),
    )


def test_build_intraday_target_weights_boost_reduce_exit():
    base = pd.DataFrame(
        {
            "date": ["2026-06-26", "2026-06-26", "2026-06-26"],
            "code": ["000001", "000002", "000003"],
            "weight": [1 / 3, 1 / 3, 1 / 3],
        }
    )
    quotes = {
        "000001": _quote("000001", 10.2, 10.0),
        "000002": _quote("000002", 9.9, 10.0),
        "000003": _quote("000003", 9.6, 10.0),
    }
    cfg = {
        "signal": {
            "boost_above": 0.01,
            "reduce_below": -0.01,
            "exit_below": -0.03,
            "boost_scale": 0.2,
            "reduce_scale": 0.5,
            "target_gross": 1.0,
        }
    }
    out = build_intraday_target_weights(
        base,
        quotes,
        signal_time=datetime(2026, 6, 26, 10, 0),
        cfg=cfg,
    )
    actions = out.set_index("code")["action"].to_dict()
    weights = out.set_index("code")["weight"]
    assert actions["000001"] == "boost"
    assert actions["000002"] == "reduce"
    assert actions["000003"] == "exit"
    assert abs(weights.sum() - 1.0) < 1e-9
    assert weights["000003"] == 0.0


def test_apply_intraday_rebalance_updates_paper_state():
    state = PortfolioState(
        nav=1.0,
        cash=0.0,
        holdings={"000001": 0.05},
        initial_nav=1.0,
    )
    target = pd.DataFrame(
        {
            "date": [pd.Timestamp("2026-06-26 10:00:00")],
            "code": ["000002"],
            "weight": [1.0],
        }
    )
    quotes = {
        "000001": _quote("000001", 10.0, 10.0),
        "000002": _quote("000002", 20.0, 20.0),
    }
    new_state, trades = apply_intraday_rebalance(
        state,
        target,
        quotes,
        signal_time=datetime(2026, 6, 26, 10, 0),
        min_turnover=0.0,
    )
    assert "000002" in new_state.holdings
    assert "000001" not in new_state.holdings
    assert not trades.empty
    assert set(trades["side"]) == {"buy", "sell"}
