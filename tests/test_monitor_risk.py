"""盘中风控检查测试。"""
from __future__ import annotations

import pandas as pd

from quant.data.realtime import RealtimeQuote
from quant.ops.risk_checks import check_risk
from quant.paper.portfolio import PortfolioState


def test_intraday_drawdown_alert():
    state = PortfolioState(nav=0.94, cash=0.0, holdings={"600519": 1.0}, open_nav=1.0)
    q = RealtimeQuote(
        code="600519",
        source="test",
        price=0.94,
        asof=pd.Timestamp.now(),
    )
    quotes = {"600519": q}
    status = check_risk(
        state,
        quotes,
        None,
        max_drawdown=0.03,
        max_single=0.5,
        max_industry=0.5,
        weight_drift_threshold=0.02,
        quote_stale_seconds=9999,
    )
    assert status["intraday_drawdown"] <= -0.05
    dd_alerts = [a for a in status["alerts"] if "回撤" in a]
    assert dd_alerts
    assert "NAV" in dd_alerts[0]
    assert "限" in dd_alerts[0]


def test_intraday_drawdown_alert_zero_threshold():
    state = PortfolioState(nav=0.999, cash=0.0, holdings={"600519": 1.0}, open_nav=1.0)
    q = RealtimeQuote(
        code="600519",
        source="test",
        price=0.999,
        asof=pd.Timestamp.now(),
    )
    status = check_risk(
        state,
        {"600519": q},
        None,
        max_drawdown=0,
        max_single=0.5,
        max_industry=0.5,
        weight_drift_threshold=0.02,
        quote_stale_seconds=9999,
    )
    dd_alerts = [a for a in status["alerts"] if "回撤" in a]
    assert dd_alerts
    assert "亏损即告警" in dd_alerts[0]


def test_intraday_drawdown_no_alert_when_flat_at_zero_threshold():
    state = PortfolioState(nav=1.0, cash=0.0, holdings={"600519": 1.0}, open_nav=1.0)
    q = RealtimeQuote(code="600519", source="test", price=1.0, asof=pd.Timestamp.now())
    status = check_risk(
        state,
        {"600519": q},
        None,
        max_drawdown=0,
        max_single=0.5,
        max_industry=0.5,
        weight_drift_threshold=0.02,
        quote_stale_seconds=9999,
    )
    assert not any("回撤" in a for a in status["alerts"])


def test_weight_drift_alert():
    state = PortfolioState(nav=1.0, cash=0.0, holdings={"600519": 1.0}, open_nav=1.0)
    q = RealtimeQuote(code="600519", source="test", price=1.0)
    tgt = pd.DataFrame({"code": ["600519"], "weight": [0.01]})
    status = check_risk(
        state,
        {"600519": q},
        tgt,
        max_drawdown=0.5,
        max_single=0.99,
        max_industry=0.99,
        weight_drift_threshold=0.02,
        quote_stale_seconds=9999,
    )
    drift_alerts = [a for a in status["alerts"] if "偏离" in a]
    assert drift_alerts
    assert "超重" in drift_alerts[0]
    assert "现" in drift_alerts[0] and "标" in drift_alerts[0]
