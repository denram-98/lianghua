"""日内动量策略（5 分钟 bar）。

逻辑：
- 用过去 lookback_bars 根 bar 的收益率做截面排序；
- 每 rebalance_bars 根 bar 调仓一次（同一时刻全市场统一）；
- 仅使用当前 bar 及之前数据，无未来函数。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class IntradayMomentumStrategy:
    n_holdings: int = 20
    lookback_bars: int = 12
    rebalance_bars: int = 12
    min_session_bars: int = 13

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        frame = prices.sort_values(["code", "date"]).copy()
        frame["date"] = pd.to_datetime(frame["date"])
        frame["session"] = frame["date"].dt.normalize()
        frame["bar_idx"] = frame.groupby("session")["date"].rank(method="dense").astype(int) - 1
        frame["mom"] = frame.groupby("code")["close"].pct_change(self.lookback_bars)

        rebalance_idx = list(range(self.rebalance_bars - 1, 48, self.rebalance_bars))
        mask = frame["bar_idx"].isin(rebalance_idx) & (frame["bar_idx"] >= self.min_session_bars - 1)
        out = frame.loc[mask, ["date", "code", "mom"]].dropna(subset=["mom"])
        return out.reset_index(drop=True)
