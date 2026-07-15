"""日内向量化回测（5/15/30/60 分钟 bar）。

约定：
- target_weights 的 date 为信号 bar 时间戳；
- 在下一根 bar 的 open 成交（无未来函数）；
- flat_at_close=True 时，每交易日最后一根 bar 按 close 清仓。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .costs import CostModel
from .engine import BacktestResult


@dataclass
class IntradayBacktestEngine:
    cost_model: CostModel = field(default_factory=CostModel)
    initial_cash: float = 1.0
    price_col: str = "close"
    execute_price_col: str = "open"
    flat_at_close: bool = True

    def run(
        self,
        prices: pd.DataFrame,
        target_weights: pd.DataFrame,
        *,
        tradeable: pd.DataFrame | None = None,
    ) -> BacktestResult:
        prices = prices.sort_values(["date", "code"]).reset_index(drop=True)
        prices["date"] = pd.to_datetime(prices["date"])
        timestamps = sorted(prices["date"].unique())
        codes = sorted(prices["code"].astype(str).unique())

        close_mat = (
            prices.pivot(index="date", columns="code", values=self.price_col)
            .reindex(index=timestamps, columns=codes)
        )
        if tradeable is None:
            tradeable_mat = self._infer_tradeable(prices, timestamps, codes)
        else:
            tradeable_mat = (
                tradeable.pivot(index="date", columns="code", values="tradeable")
                .reindex(index=timestamps, columns=codes)
                .fillna(False)
                .astype(bool)
            )

        tw_long = target_weights.copy()
        tw_long["date"] = pd.to_datetime(tw_long["date"])
        tw_wide = (
            tw_long.pivot(index="date", columns="code", values="weight")
            .reindex(index=timestamps, columns=codes)
        )
        signal_times = set(tw_wide.dropna(how="all").index)
        session_last = self._session_last_timestamps(prices)

        weights_path = pd.DataFrame(0.0, index=timestamps, columns=codes)
        nav = pd.Series(self.initial_cash, index=timestamps, dtype=float)
        turnover = pd.Series(0.0, index=timestamps, dtype=float)
        cost_series = pd.Series(0.0, index=timestamps, dtype=float)
        trade_records: list[dict] = []

        prev_w = pd.Series(0.0, index=codes)
        last_nav = self.initial_cash

        for i, ts in enumerate(timestamps):
            if i > 0:
                prev_ts = timestamps[i - 1]
                r = close_mat.loc[ts] / close_mat.loc[prev_ts] - 1.0
                r = r.fillna(0.0)
                port_r = float((prev_w * r).sum())
                last_nav *= 1.0 + port_r

            if i > 0 and timestamps[i - 1] in signal_times:
                signal_ts = timestamps[i - 1]
                tgt = tw_wide.loc[signal_ts].fillna(0.0)
                tradable = tradeable_mat.loc[ts].fillna(False)
                blocked = ~tradable
                executed_w = tgt.where(~blocked, prev_w)
                gross = float(executed_w.sum())
                if gross > 0:
                    executed_w = executed_w / gross
                tov = float((executed_w - prev_w).abs().sum())
                if tov > 1e-12:
                    cost = self.cost_model.turnover_cost(tov)
                    turnover.loc[ts] = tov
                    cost_series.loc[ts] = cost
                    last_nav *= 1.0 - cost
                    trade_records.append(
                        {
                            "signal_date": signal_ts,
                            "execute_date": ts,
                            "turnover": tov,
                            "cost": cost,
                            "n_holdings": int((executed_w > 0).sum()),
                            "blocked_count": int(blocked.sum()),
                            "kind": "rebalance",
                        }
                    )
                    prev_w = executed_w

            if self.flat_at_close and ts in session_last and float(prev_w.sum()) > 1e-12:
                tov = float(prev_w.abs().sum())
                cost = self.cost_model.turnover_cost(tov)
                turnover.loc[ts] = turnover.loc[ts] + tov
                cost_series.loc[ts] = cost_series.loc[ts] + cost
                last_nav *= 1.0 - cost
                trade_records.append(
                    {
                        "signal_date": ts,
                        "execute_date": ts,
                        "turnover": tov,
                        "cost": cost,
                        "n_holdings": 0,
                        "blocked_count": 0,
                        "kind": "flat_close",
                    }
                )
                prev_w = pd.Series(0.0, index=codes)

            weights_path.loc[ts] = prev_w
            nav.loc[ts] = last_nav

        daily_nav = nav.groupby(nav.index.normalize()).last()
        daily_returns = daily_nav.pct_change().fillna(0.0)
        bar_returns = nav.pct_change().fillna(0.0)

        return BacktestResult(
            nav=nav,
            daily_returns=daily_returns,
            weights=weights_path,
            turnover=turnover,
            trades=pd.DataFrame(trade_records),
            cost=cost_series,
            metadata={
                "mode": "intraday",
                "n_bars": len(timestamps),
                "n_codes": len(codes),
                "n_rebalances": len(signal_times),
                "n_trading_days": int(daily_nav.shape[0]),
                "bar_returns": bar_returns,
            },
        )

    @staticmethod
    def _session_last_timestamps(prices: pd.DataFrame) -> set[pd.Timestamp]:
        frame = prices[["date"]].drop_duplicates().copy()
        frame["date"] = pd.to_datetime(frame["date"])
        frame["session"] = frame["date"].dt.normalize()
        last = frame.groupby("session")["date"].max()
        return set(last.tolist())

    @staticmethod
    def _infer_tradeable(
        prices: pd.DataFrame,
        timestamps: list,
        codes: list,
    ) -> pd.DataFrame:
        df = prices.copy()
        if "tradeable" in df.columns:
            out = (
                df.pivot(index="date", columns="code", values="tradeable")
                .reindex(index=timestamps, columns=codes)
                .fillna(False)
                .astype(bool)
            )
            return out
        tradable = ~df["is_suspended"].fillna(False) & ~df["is_st"].fillna(False)
        return (
            df.assign(tradeable=tradable)
            .pivot(index="date", columns="code", values="tradeable")
            .reindex(index=timestamps, columns=codes)
            .fillna(False)
            .astype(bool)
        )
