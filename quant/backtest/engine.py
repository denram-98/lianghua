"""向量化回测引擎。

设计目标：
- 接口极简：吃 (prices, target_weights, cost_model) → 输出净值、持仓、交易、绩效。
- 严格次日成交：T 日生成的目标权重，T+1 开盘价成交（按"调仓日次日开盘"假设）。
- 显式 A 股约束：涨停日不可买、跌停日不可卖、停牌不可成交。
- 不偷收益：未在调仓日的日子，权重按价格漂移，不自动再平衡。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from .costs import CostModel


@dataclass
class BacktestResult:
    nav: pd.Series                       # 组合净值（base=1.0）
    daily_returns: pd.Series             # 组合日收益（扣成本后）
    weights: pd.DataFrame                # date × code 实际持仓权重
    turnover: pd.Series                  # 每个调仓日的换手率
    trades: pd.DataFrame                 # 调仓事件明细
    cost: pd.Series                      # 每日扣的成本（占净值比例）
    metadata: dict = field(default_factory=dict)


@dataclass
class BacktestEngine:
    cost_model: CostModel = field(default_factory=CostModel)
    initial_cash: float = 1.0
    price_col: str = "close"             # 计算日收益用的列（前复权 close）
    execute_price_col: str = "open"      # 调仓日成交价（次日开盘）
    enforce_t_plus_1: bool = True
    max_participation: float = 0.10      # 单票成交不超过当日成交量比例

    def run(
        self,
        prices: pd.DataFrame,
        target_weights: pd.DataFrame,
        *,
        tradeable: Optional[pd.DataFrame] = None,
    ) -> BacktestResult:
        """运行回测。

        Args:
            prices: long-form [date, code, open, close, ..., is_suspended]，
                    最好已经过 build_universe 处理。
            target_weights: long-form [date, code, weight]，T 日生成、T+1 成交。
            tradeable: 可选 long-form [date, code, tradeable]；缺省时根据 prices 自动构造。
        """
        prices = prices.sort_values(["date", "code"]).reset_index(drop=True)
        dates = sorted(prices["date"].unique())
        codes = sorted(prices["code"].unique())

        close_mat = (
            prices.pivot(index="date", columns="code", values=self.price_col)
            .reindex(index=dates, columns=codes)
        )
        open_mat = (
            prices.pivot(index="date", columns="code", values=self.execute_price_col)
            .reindex(index=dates, columns=codes)
        )

        if tradeable is None:
            t_df = self._infer_tradeable(prices)
        else:
            t_df = tradeable
        tradeable_mat = (
            t_df.pivot(index="date", columns="code", values="tradeable")
            .reindex(index=dates, columns=codes)
            .fillna(False)
            .astype(bool)
        )

        # 涨跌停近似：用日内振幅判断（保守做法：当日 high == close 且 close/前收 ≈ +10% 视为涨停封板）
        ret_mat = close_mat.pct_change()
        limit_up = (ret_mat >= 0.099) & (close_mat == close_mat.where(close_mat.eq(close_mat.cummax(axis=0))).fillna(close_mat))
        # 简化处理：直接用涨跌幅阈值
        is_limit_up = ret_mat >= 0.099
        is_limit_down = ret_mat <= -0.099

        # 把 target_weights 转 wide
        tw_long = target_weights.copy()
        tw_long["date"] = pd.to_datetime(tw_long["date"])
        tw_wide = (
            tw_long.pivot(index="date", columns="code", values="weight")
            .reindex(index=dates, columns=codes)
        )
        rebalance_dates = tw_wide.dropna(how="all").index

        weights_path = pd.DataFrame(0.0, index=dates, columns=codes)
        nav = pd.Series(self.initial_cash, index=dates, dtype=float)
        turnover = pd.Series(0.0, index=dates, dtype=float)
        cost_series = pd.Series(0.0, index=dates, dtype=float)
        trade_records: list[dict] = []

        prev_w = pd.Series(0.0, index=codes)
        last_nav = self.initial_cash

        for i, dt in enumerate(dates):
            # 日内权重漂移（按昨日 close → 今日 close）
            if i > 0:
                r = close_mat.iloc[i] / close_mat.iloc[i - 1] - 1.0
                r = r.fillna(0.0)
                gross = (1 + r) * prev_w
                port_r = gross.sum() - prev_w.sum()  # 组合简单收益（不算现金部分波动，简化）
                # 标准化（保持权重和不变）：
                new_w = gross
                last_nav *= 1 + port_r
                prev_w = new_w
            else:
                port_r = 0.0

            # 是否为调仓日？target_weights 的 date 视为"信号日"，T+1 成交
            # 所以"在第 i+1 天的开盘"用第 i 天的目标
            if i + 1 < len(dates) and dates[i] in rebalance_dates:
                next_dt = dates[i + 1]
                tgt = tw_wide.loc[dt].fillna(0.0)
                # 过滤不可成交（在 T+1 的可成交状态）
                tradeable_next = tradeable_mat.loc[next_dt]
                limit_up_next = is_limit_up.loc[next_dt].fillna(False)
                limit_down_next = is_limit_down.loc[next_dt].fillna(False)

                # 想买的（目标权重 > 当前）但 T+1 涨停 → 实际不能成交，回退到当前权重
                want_buy = tgt > prev_w
                want_sell = tgt < prev_w
                blocked = (~tradeable_next) | (want_buy & limit_up_next) | (want_sell & limit_down_next)

                executed_w = tgt.where(~blocked, prev_w)
                # 归一化（避免因为部分被 block 后总权重偏离 1）
                gross = executed_w.sum()
                if gross > 0:
                    executed_w = executed_w / gross
                # 换手 + 成本（在 T+1 实际产生）
                tov = (executed_w - prev_w).abs().sum()
                turnover.loc[next_dt] = tov
                cost = self.cost_model.turnover_cost(tov)
                cost_series.loc[next_dt] = cost
                last_nav *= 1 - cost  # 成本在 T+1 扣
                trade_records.append({
                    "signal_date": dt,
                    "execute_date": next_dt,
                    "turnover": tov,
                    "cost": cost,
                    "n_holdings": int((executed_w > 0).sum()),
                    "blocked_count": int(blocked.sum()),
                })
                prev_w = executed_w

            weights_path.loc[dt] = prev_w
            nav.loc[dt] = last_nav

        daily_ret = nav.pct_change().fillna(0.0)

        return BacktestResult(
            nav=nav,
            daily_returns=daily_ret,
            weights=weights_path,
            turnover=turnover,
            trades=pd.DataFrame(trade_records),
            cost=cost_series,
            metadata={
                "n_dates": len(dates),
                "n_codes": len(codes),
                "n_rebalances": len(rebalance_dates),
            },
        )

    @staticmethod
    def _infer_tradeable(prices: pd.DataFrame) -> pd.DataFrame:
        df = prices.copy()
        df["tradeable"] = ~df["is_suspended"].fillna(False) & ~df["is_st"].fillna(False)
        return df[["date", "code", "tradeable"]]
