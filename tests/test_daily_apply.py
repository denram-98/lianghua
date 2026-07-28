"""仿真日更归档测试。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from quant.data.realtime import OpenQuote
from quant.features.paper_trading.daily_apply import (
    _codes_needing_open_supplement,
    _execution_quote_codes,
    _supplement_open_prices,
    resolve_trades_archive_path,
)
from quant.paper.portfolio import PortfolioState


def test_resolve_trades_archive_path_by_execute_date(tmp_path: Path):
    trades = pd.DataFrame(
        {
            "code": ["600519"],
            "side": ["buy"],
            "execute_date": ["2026-06-09"],
            "signal_date": ["2026-06-08"],
        }
    )
    path = resolve_trades_archive_path(tmp_path, trades)
    assert path == tmp_path / "2026-06-09" / "actual_trades.csv"
    assert path.parent.is_dir()


def test_execution_quote_codes_includes_holdings():
    state = PortfolioState(holdings={"301536": 1.0, "600519": 2.0})
    target = pd.DataFrame({"date": ["2026-06-26"], "code": ["000001"], "weight": [1.0]})
    codes = _execution_quote_codes(state, target)
    assert codes == ["000001", "301536", "600519"]


def test_codes_needing_open_supplement_partial_day():
    prices = pd.DataFrame(
        {
            "date": ["2026-06-26", "2026-06-25"],
            "code": ["000001", "301536"],
            "open": [10.0, 9.0],
            "close": [10.1, 9.1],
        }
    )
    missing = _codes_needing_open_supplement(
        prices,
        pd.Timestamp("2026-06-26"),
        ["000001", "301536", "600519"],
    )
    assert missing == ["301536", "600519"]


def test_supplement_open_prices_fills_missing_holdings_only(monkeypatch):
    prices = pd.DataFrame(
        {
            "date": ["2026-06-26"],
            "code": ["000001"],
            "open": [10.0],
            "close": [10.1],
            "is_suspended": [False],
            "is_st": [False],
        }
    )

    class FakeMgr:
        def get_open_quotes(self, codes, trade_date, **kwargs):
            assert codes == ["301536"]
            assert pd.Timestamp(trade_date) == pd.Timestamp("2026-06-26")
            return [
                OpenQuote(
                    code="301536",
                    trade_date="2026-06-26",
                    open_price=20.0,
                    status="verified",
                    price_source="tencent",
                    price_asof=pd.Timestamp("2026-06-26 09:31:00"),
                    open_verified=True,
                    fallback_sources=["akshare_sina"],
                )
            ]

    monkeypatch.setattr(
        "quant.features.paper_trading.daily_apply.build_realtime_for_open",
        lambda cfg: FakeMgr(),
    )
    out = _supplement_open_prices(
        prices,
        pd.Timestamp("2026-06-26"),
        ["000001", "301536"],
        data_cfg={"realtime": {"open_execution": {"retry_seconds": [0]}}},
    )
    out["date"] = pd.to_datetime(out["date"])
    on_day = out[out["date"] == pd.Timestamp("2026-06-26")]
    assert set(on_day["code"]) == {"000001", "301536"}
    assert float(on_day.loc[on_day["code"] == "301536", "open"].iloc[0]) == 20.0
    remote = on_day[on_day["code"] == "301536"].iloc[0]
    assert bool(remote["open_verified"]) is True
    assert remote["price_source"] == "tencent"
    assert remote["fallback_sources"] == "akshare_sina"
