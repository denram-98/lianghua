"""research 日内策略工厂（仅 intraday 实验配置）。"""
from __future__ import annotations

from quant.strategies.intraday_momentum import IntradayMomentumStrategy

from . import load_intraday_experiment


def make_intraday_strategy():
    s = load_intraday_experiment()["strategy"]
    name = s.get("name", "intraday_momentum")
    if name == "intraday_momentum":
        return IntradayMomentumStrategy(
            n_holdings=int(s.get("n_holdings", 20)),
            lookback_bars=int(s.get("lookback_bars", 12)),
            rebalance_bars=int(s.get("rebalance_bars", 12)),
            min_session_bars=int(s.get("min_session_bars", 13)),
        )
    raise ValueError(f"不支持的日内策略: {name}")
