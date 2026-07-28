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

        prev_close_w = pd.Series(0.0, index=codes)
        last_nav = self.initial_cash

        for i, dt in enumerate(dates):
            current_w = prev_close_w.copy()

            # 旧持仓先承担昨日收盘到今日开盘的隔夜收益。
            if i > 0:
                overnight = open_mat.iloc[i] / close_mat.iloc[i - 1] - 1.0
                overnight = overnight.replace([np.inf, -np.inf], np.nan).fillna(0.0)
                open_factor = 1.0 + float((current_w * overnight).sum())
                last_nav *= open_factor
                if open_factor > 0:
                    current_w = current_w * (1.0 + overnight) / open_factor

            # T 日收盘生成的目标权重，只在 T+1 开盘执行。
            signal_dt = dates[i - 1] if i > 0 else None
            if signal_dt is not None and signal_dt in rebalance_dates:
                tgt = tw_wide.loc[signal_dt].fillna(0.0)
                tradeable_open = tradeable_mat.loc[dt] & open_mat.loc[dt].notna()
                open_gap = (
                    open_mat.loc[dt] / close_mat.iloc[i - 1] - 1.0
                ).replace([np.inf, -np.inf], np.nan)
                want_buy = tgt > current_w
                want_sell = tgt < current_w
                blocked = (
                    (~tradeable_open)
                    | (want_buy & open_gap.ge(0.099).fillna(False))
                    | (want_sell & open_gap.le(-0.099).fillna(False))
                )

                executed_w = current_w.copy()
                fixed = float(current_w[blocked].sum())
                desired = tgt[~blocked].clip(lower=0.0)
                budget = max(0.0, 1.0 - fixed)
                desired_total = float(desired.sum())
                if desired_total > 0:
                    executed_w.loc[~blocked] = desired * (budget / desired_total)
                else:
                    executed_w.loc[~blocked] = 0.0

                tov = float((executed_w - current_w).abs().sum())
                turnover.loc[dt] = tov
                cost = self.cost_model.turnover_cost(tov)
                cost_series.loc[dt] = cost
                last_nav *= 1 - cost
                trade_records.append({
                    "signal_date": signal_dt,
                    "execute_date": dt,
                    "turnover": tov,
                    "cost": cost,
                    "n_holdings": int((executed_w > 0).sum()),
                    "blocked_count": int(blocked.sum()),
                })
                current_w = executed_w

            # 开盘成交后的持仓获得当日开盘到收盘收益。
            intraday = open_mat.iloc[i].copy()
            intraday = close_mat.iloc[i] / intraday - 1.0
            intraday = intraday.replace([np.inf, -np.inf], np.nan).fillna(0.0)
            close_factor = 1.0 + float((current_w * intraday).sum())
            last_nav *= close_factor
            if close_factor > 0:
                prev_close_w = current_w * (1.0 + intraday) / close_factor
            else:
                prev_close_w = current_w

            weights_path.loc[dt] = prev_close_w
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
