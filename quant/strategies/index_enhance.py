"""策略 C：指数增强（月频）。

简化版做法：
    - 基准：合成数据集里的"全市场等权指数"
    - 增强：在基准成分内，根据动量 + 低波打分，超配 Top N、减仓 Bottom N
    - 控制：跟踪误差通过持仓权重偏离上限控制
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..factors import momentum, volatility_quality, cross_section_zscore, compose_factors


@dataclass
class IndexEnhanceStrategy:
    base_n: int = 80                       # 基准成分数量（合成数据没有真实指数）
    overweight_n: int = 30                 # 超配数量
    rebalance_freq: str = "M"
    max_active_weight: float = 0.01        # 单票相对基准的最大偏离

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        # 用市值代理（合成数据里用 close * volume 滚动均值的对数）
        df = prices.copy()
        df["mktcap_proxy"] = (df["close"] * df["volume"]).groupby(df["code"]).transform(
            lambda s: s.rolling(20, min_periods=10).mean()
        )

        # 每月末取基准成分：mktcap_proxy 排名前 base_n
        df["date"] = pd.to_datetime(df["date"])
        df["period"] = df["date"].dt.to_period(self.rebalance_freq)
        last_day = df.groupby("period")["date"].transform("max")
        rebal = df[df["date"] == last_day].copy()
        rebal["rank"] = rebal.groupby("date")["mktcap_proxy"].rank(ascending=False)
        rebal["in_base"] = rebal["rank"] <= self.base_n

        # 因子打分
        f_mom = momentum(prices, lookback=120, skip=20).rename(columns={"value": "mom"})
        f_lv = volatility_quality(prices, lookback=60).rename(columns={"value": "low_vol"})
        f_mom = cross_section_zscore(f_mom, "mom")
        f_lv = cross_section_zscore(f_lv, "low_vol")
        composite = compose_factors(
            [f_mom, f_lv],
            weights={"mom": 0.5, "low_vol": 0.5},
        )

        merged = rebal.merge(composite[["date", "code", "score"]], on=["date", "code"], how="left")
        merged = merged[merged["in_base"].fillna(False)]
        return merged[["date", "code", "score"]]
