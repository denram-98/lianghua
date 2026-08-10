"""用历史日线驱动真实模拟盘持仓状态机，并生成资金守恒账本。"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from quant.backtest import BacktestResult, CostModel

from .portfolio import (
    PortfolioState,
    apply_daily_rebalance_detailed,
)


@dataclass
class PaperReplayResult:
    state: PortfolioState
    ledger: pd.DataFrame
    trades: pd.DataFrame
    weights: pd.DataFrame
    execution_snapshots: pd.DataFrame


@dataclass
class HoldReviewReplayResult:
    """日常持仓审查策略的有状态历史回放结果。"""

    result: BacktestResult
    state: PortfolioState
    ledger: pd.DataFrame
    target_weights: pd.DataFrame
    execution_snapshots: pd.DataFrame


def replay_hold_review_strategy(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    cost_model: CostModel,
    *,
    n_holdings: int,
    hold_buffer: int = 0,
    factor_weights: dict[str, float] | None = None,
    initial_cash: float = 1.0,
    tolerance: float = 1e-8,
) -> HoldReviewReplayResult:
    """逐日重放“评分 → 持仓审查 → 次日开盘成交 → 状态反馈”。

    与先生成全历史目标权重再交给向量化引擎不同，本函数在每个执行日
    都从 ``PortfolioState.holdings`` 读取实际旧仓。停牌、涨跌停或缺价
    导致的未成交持仓会因此进入下一次持仓审查。
    """
    from quant.features.portfolio_construction.hold_review import (
        hold_review_weights_for_date,
    )

    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    frame = frame.sort_values(["date", "code"]).reset_index(drop=True)
    dates = pd.DatetimeIndex(frame["date"].drop_duplicates())

    score_frame = signals.copy()
    score_frame["date"] = pd.to_datetime(score_frame["date"]).dt.normalize()
    score_days = {
        pd.Timestamp(dt): group.copy()
        for dt, group in score_frame.groupby("date")
    }

    state = PortfolioState(
        nav=initial_cash,
        cash=initial_cash,
        initial_nav=initial_cash,
    )
    if dates.empty:
        empty_series = pd.Series(dtype=float)
        result = BacktestResult(
            nav=empty_series,
            daily_returns=empty_series,
            weights=pd.DataFrame(),
            turnover=empty_series,
            trades=pd.DataFrame(),
            cost=empty_series,
            metadata={
                "execution_mode": "stateful_hold_review",
                "n_dates": 0,
                "n_rebalances": 0,
            },
        )
        return HoldReviewReplayResult(
            result=result,
            state=state,
            ledger=pd.DataFrame(),
            target_weights=pd.DataFrame(),
            execution_snapshots=pd.DataFrame(),
        )

    days = {
        pd.Timestamp(dt): group.copy()
        for dt, group in frame.groupby("date")
    }
    ledger_rows: list[dict] = []
    trade_frames: list[pd.DataFrame] = []
    snapshot_frames: list[pd.DataFrame] = []
    target_frames: list[pd.DataFrame] = []
    weight_rows: list[dict] = []
    turnover_by_date = pd.Series(0.0, index=dates, dtype=float)
    cost_by_date = pd.Series(0.0, index=dates, dtype=float)
    last_close: dict[str, float] = {}
    previous_date: pd.Timestamp | None = None
    previous_valuation_day: pd.DataFrame | None = None

    for dt_value in dates:
        dt = pd.Timestamp(dt_value)
        day = days[dt]
        present_codes = set(day["code"])
        stale_holdings = sorted(set(state.holdings) - present_codes)
        synthetic_rows: list[dict] = []
        for code in stale_holdings:
            px = last_close.get(code)
            if px is None:
                raise ValueError(
                    f"{dt:%Y-%m-%d} 持仓 {code} 无当日行情且无历史收盘价"
                )
            synthetic_rows.append(
                {
                    "date": dt,
                    "code": code,
                    "open": px,
                    "close": px,
                    "is_suspended": True,
                    "is_st": False,
                    "tradeable": False,
                    "industry": pd.NA,
                }
            )
        valuation_day = (
            pd.concat([day, pd.DataFrame(synthetic_rows)], ignore_index=True)
            if synthetic_rows
            else day
        )

        day_cost_amount = 0.0
        blocked_orders = 0
        if (
            previous_date is not None
            and previous_valuation_day is not None
            and previous_date in score_days
        ):
            decision = hold_review_weights_for_date(
                days[previous_date],
                score_days[previous_date],
                previous_date,
                previous_codes=set(state.holdings),
                n_holdings=n_holdings,
                hold_buffer=hold_buffer,
                factor_weights=factor_weights,
            )
            if not decision.empty:
                execution_target = decision.copy()
                execution_target["signal_date"] = previous_date
                execution_target["date"] = dt
                target_frames.append(execution_target)

                price_window = pd.concat(
                    [previous_valuation_day, valuation_day],
                    ignore_index=True,
                )
                execution = apply_daily_rebalance_detailed(
                    state,
                    price_window,
                    execution_target,
                    cost_model,
                )
                state, trades = execution.state, execution.trades
                if not execution.execution_snapshots.empty:
                    snapshot_frames.append(execution.execution_snapshots)
                if not trades.empty:
                    trades["signal_date"] = previous_date.strftime("%Y-%m-%d")
                    day_cost_amount = float(trades["cost"].sum())
                    blocked_orders = int((trades["status"] == "blocked").sum())
                    turnover_by_date.loc[dt] = float(
                        trades["portfolio_turnover"].iloc[0]
                    )
                    cost_by_date.loc[dt] = float(
                        trades["portfolio_cost_rate"].iloc[0]
                    )
                    trade_frames.append(trades)

        close_px = valuation_day.set_index("code")["close"]
        missing = sorted(set(state.holdings) - set(close_px.index))
        if missing:
            raise ValueError(
                f"{dt:%Y-%m-%d} 缺少持仓收盘价，无法做资金守恒审计: {missing[:5]}"
            )
        holdings_value = float(
            sum(state.holdings[c] * float(close_px[c]) for c in state.holdings)
        )
        state.nav = float(state.cash + holdings_value)
        conservation_error = float(state.nav - state.cash - holdings_value)
        allowed = tolerance * max(1.0, abs(state.nav))
        if abs(conservation_error) > allowed:
            raise ValueError(
                f"{dt:%Y-%m-%d} 收盘资金不守恒: error={conservation_error:.12f}"
            )

        for code, shares in state.holdings.items():
            value = float(shares) * float(close_px[code])
            weight_rows.append(
                {
                    "date": dt,
                    "code": code,
                    "weight": value / state.nav if state.nav > 0 else 0.0,
                }
            )
        ledger_rows.append(
            {
                "date": dt,
                "cash": float(state.cash),
                "holdings_value": holdings_value,
                "nav": float(state.nav),
                "trade_cost": day_cost_amount,
                "turnover": float(turnover_by_date.loc[dt]),
                "n_holdings": len(state.holdings),
                "blocked_orders": blocked_orders,
                "stale_price_holdings": len(stale_holdings),
                "conservation_error": conservation_error,
            }
        )

        for code, px in day.set_index("code")["close"].items():
            if pd.notna(px) and float(px) > 0:
                last_close[str(code)] = float(px)
        previous_date = dt
        previous_valuation_day = valuation_day

    ledger = pd.DataFrame(ledger_rows)
    nav = ledger.set_index("date")["nav"].astype(float)
    daily_returns = nav.pct_change().fillna(0.0)
    if weight_rows:
        weights = (
            pd.DataFrame(weight_rows)
            .pivot(index="date", columns="code", values="weight")
            .reindex(index=dates)
            .fillna(0.0)
        )
    else:
        weights = pd.DataFrame(index=dates)
    trades = (
        pd.concat(trade_frames, ignore_index=True)
        if trade_frames
        else pd.DataFrame()
    )
    targets = (
        pd.concat(target_frames, ignore_index=True)
        if target_frames
        else pd.DataFrame()
    )
    result = BacktestResult(
        nav=nav,
        daily_returns=daily_returns,
        weights=weights,
        turnover=turnover_by_date,
        trades=trades,
        cost=cost_by_date,
        metadata={
            "execution_mode": "stateful_hold_review",
            "n_dates": len(dates),
            "n_codes": frame["code"].nunique(),
            "n_rebalances": int((turnover_by_date > 0).sum()),
            "n_target_reviews": (
                int(targets["date"].nunique()) if not targets.empty else 0
            ),
            "blocked_orders": (
                int((trades["status"] == "blocked").sum())
                if not trades.empty
                else 0
            ),
            "max_conservation_error": float(
                ledger["conservation_error"].abs().max()
            ),
        },
    )
    return HoldReviewReplayResult(
        result=result,
        state=state,
        ledger=ledger,
        target_weights=targets,
        execution_snapshots=(
            pd.concat(snapshot_frames, ignore_index=True)
            if snapshot_frames
            else pd.DataFrame()
        ),
    )

def replay_paper_portfolio(
    prices: pd.DataFrame,
    target_weights: pd.DataFrame,
    cost_model: CostModel,
    *,
    initial_cash: float = 1_000_000.0,
    enforce_t_plus_1: bool = True,
    tolerance: float = 1e-8,
) -> PaperReplayResult:
    """逐日回放现金/股数状态机，并在每天收盘检查 NAV 守恒。

    target_weights 的日期视为信号日；默认在下一个有行情的交易日开盘执行。
    """
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    frame = frame.sort_values(["date", "code"]).reset_index(drop=True)
    dates = pd.DatetimeIndex(frame["date"].drop_duplicates())
    if dates.empty:
        state = PortfolioState(
            nav=initial_cash,
            cash=initial_cash,
            initial_nav=initial_cash,
        )
        return PaperReplayResult(
            state,
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(),
        )

    tw = target_weights.copy()
    tw["date"] = pd.to_datetime(tw["date"]).dt.normalize()
    by_signal = {pd.Timestamp(dt): group.copy() for dt, group in tw.groupby("date")}
    execution_schedule: dict[pd.Timestamp, tuple[pd.Timestamp, pd.DataFrame]] = {}
    for signal_date, weights in by_signal.items():
        candidates = dates[dates > signal_date] if enforce_t_plus_1 else dates[dates >= signal_date]
        if len(candidates) == 0:
            continue
        execute_date = pd.Timestamp(candidates[0])
        execution_schedule[execute_date] = (signal_date, weights)

    days = {pd.Timestamp(dt): group.copy() for dt, group in frame.groupby("date")}
    state = PortfolioState(
        nav=initial_cash,
        cash=initial_cash,
        initial_nav=initial_cash,
    )
    ledger_rows: list[dict] = []
    trade_frames: list[pd.DataFrame] = []
    snapshot_frames: list[pd.DataFrame] = []
    weight_rows: list[dict] = []
    previous_date: pd.Timestamp | None = None
    last_close: dict[str, float] = {}

    for dt in dates:
        dt = pd.Timestamp(dt)
        day = days[dt]
        present_codes = set(day["code"])
        stale_holdings = sorted(set(state.holdings) - present_codes)
        synthetic_rows: list[dict] = []
        for code in stale_holdings:
            px = last_close.get(code)
            if px is None:
                raise ValueError(
                    f"{dt:%Y-%m-%d} 持仓 {code} 无当日行情且无历史收盘价"
                )
            synthetic_rows.append(
                {
                    "date": dt,
                    "code": code,
                    "open": px,
                    "close": px,
                    "is_suspended": True,
                    "is_st": False,
                }
            )
        valuation_day = (
            pd.concat([day, pd.DataFrame(synthetic_rows)], ignore_index=True)
            if synthetic_rows
            else day
        )
        day_cost = 0.0
        blocked_orders = 0
        if dt in execution_schedule:
            signal_date, weights = execution_schedule[dt]
            execution_weights = weights.copy()
            execution_weights["signal_date"] = signal_date
            execution_weights["date"] = dt
            price_window = valuation_day
            if previous_date is not None:
                price_window = pd.concat(
                    [days[previous_date], valuation_day],
                    ignore_index=True,
                )
            execution = apply_daily_rebalance_detailed(
                state,
                price_window,
                execution_weights,
                cost_model,
            )
            state, trades = execution.state, execution.trades
            if not execution.execution_snapshots.empty:
                snapshot_frames.append(execution.execution_snapshots)
            if not trades.empty:
                trades["signal_date"] = signal_date.strftime("%Y-%m-%d")
                day_cost = float(trades["cost"].sum())
                blocked_orders = int((trades["status"] == "blocked").sum())
                trade_frames.append(trades)

        close_px = valuation_day.set_index("code")["close"]
        missing = sorted(set(state.holdings) - set(close_px.index))
        if missing:
            raise ValueError(
                f"{dt:%Y-%m-%d} 缺少持仓收盘价，无法做资金守恒审计: {missing[:5]}"
            )
        holdings_value = float(
            sum(state.holdings[c] * float(close_px[c]) for c in state.holdings)
        )
        expected_nav = float(state.cash + holdings_value)
        state.nav = expected_nav
        conservation_error = float(state.nav - state.cash - holdings_value)
        allowed = tolerance * max(1.0, abs(state.nav))
        if abs(conservation_error) > allowed:
            raise ValueError(
                f"{dt:%Y-%m-%d} 收盘资金不守恒: error={conservation_error:.12f}"
            )
        for code, shares in state.holdings.items():
            value = float(shares) * float(close_px[code])
            weight_rows.append(
                {
                    "date": dt,
                    "code": code,
                    "weight": value / state.nav if state.nav > 0 else 0.0,
                }
            )
        ledger_rows.append(
            {
                "date": dt,
                "cash": float(state.cash),
                "holdings_value": holdings_value,
                "nav": float(state.nav),
                "trade_cost": day_cost,
                "n_holdings": len(state.holdings),
                "blocked_orders": blocked_orders,
                "stale_price_holdings": len(stale_holdings),
                "conservation_error": conservation_error,
            }
        )
        for code, px in day.set_index("code")["close"].items():
            if pd.notna(px) and float(px) > 0:
                last_close[str(code)] = float(px)
        previous_date = dt

    trades = pd.concat(trade_frames, ignore_index=True) if trade_frames else pd.DataFrame()
    weights = (
        pd.DataFrame(weight_rows)
        .pivot(index="date", columns="code", values="weight")
        .reindex(index=dates)
        .fillna(0.0)
        if weight_rows
        else pd.DataFrame(index=dates)
    )
    snapshots = (
        pd.concat(snapshot_frames, ignore_index=True)
        if snapshot_frames
        else pd.DataFrame()
    )
    return PaperReplayResult(
        state,
        pd.DataFrame(ledger_rows),
        trades,
        weights,
        snapshots,
    )
