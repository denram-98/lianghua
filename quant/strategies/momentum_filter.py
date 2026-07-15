"""策略 B：动量 + 大盘趋势过滤（周频）。

逻辑：
    - 个股动量：过去 N 日相对强弱
    - 趋势过滤：大盘指数（等权全市场代理）20 日均线之上才开仓，否则空仓
    - 调仓：每周末
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..factors import momentum, cross_section_zscore


@dataclass
class MomentumFilterStrategy:
    n_holdings: int = 30
    momentum_lookback: int = 60
    momentum_skip: int = 5
    trend_window: int = 20
    rebalance_freq: str = "W"

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        f_mom = momentum(prices, lookback=self.momentum_lookback, skip=self.momentum_skip)
        f_mom = f_mom.rename(columns={"value": "mom"})
        f_mom = cross_section_zscore(f_mom, "mom")

        # 等权"大盘指数"：每日全市场 close 均值
        market = (
            prices.groupby("date")["close"].mean().rename("mkt").to_frame()
        )
        market["mkt_ma"] = market["mkt"].rolling(self.trend_window).mean()
        market["bull"] = market["mkt"] > market["mkt_ma"]
        market = market.reset_index()

        out = f_mom.merge(market[["date", "bull"]], on="date", how="left")
        out["mom"] = out["mom"].where(out["bull"].fillna(False), other=float("nan"))

        out["date"] = pd.to_datetime(out["date"])
        out["period"] = out["date"].dt.to_period(self.rebalance_freq)
        last_day = out.groupby("period")["date"].transform("max")
        out = out[out["date"] == last_day]
        return out[["date", "code", "mom"]].dropna()
