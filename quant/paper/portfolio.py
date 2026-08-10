"""仿真盘持仓状态：跨日持久化、当日开盘调仓、成交记录。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from quant.ops.run_safety import atomic_write_csv, atomic_write_json

from quant.backtest import BacktestEngine, CostModel
from quant.data.calendar import trading_days_between


@dataclass
class PortfolioState:
    nav: float = 1.0
    cash: float = 1.0
    holdings: dict[str, float] = field(default_factory=dict)
    last_signal_date: Optional[str] = None
    last_execute_date: Optional[str] = None
    open_nav: Optional[float] = None
    open_nav_date: Optional[str] = None
    initial_nav: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PortfolioState:
        holdings = data.get("holdings") or {}
        if not isinstance(holdings, dict):
            holdings = {}
        return cls(
            nav=float(data.get("nav", 1.0)),
            cash=float(data.get("cash", 1.0)),
            holdings={str(k): float(v) for k, v in holdings.items()},
            last_signal_date=data.get("last_signal_date"),
            last_execute_date=data.get("last_execute_date"),
            open_nav=data.get("open_nav"),
            open_nav_date=data.get("open_nav_date"),
            initial_nav=float(data.get("initial_nav", 1.0)),
        )

@dataclass
class RebalanceExecutionResult:
    """执行状态机的结果及其只读三层组合快照。"""

    state: PortfolioState
    trades: pd.DataFrame
    execution_snapshots: pd.DataFrame

def load_state(path: Path) -> PortfolioState:
    if not path.exists():
        return PortfolioState()
    with path.open(encoding="utf-8") as f:
        return PortfolioState.from_dict(json.load(f))


def save_state(path: Path, state: PortfolioState) -> None:
    atomic_write_json(path, state.to_dict())


def _next_trading_day(after: pd.Timestamp) -> Optional[pd.Timestamp]:
    start = after + pd.Timedelta(days=1)
    end = after + pd.Timedelta(days=15)
    sessions = trading_days_between(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    if len(sessions) == 0:
        return None
    return pd.Timestamp(sessions[0])


def _portfolio_value_at_prices(
    state: PortfolioState,
    price_row: pd.Series,
) -> float:
    val = state.cash
    missing: list[str] = []
    for code, shares in state.holdings.items():
        px = price_row.get(code)
        if px is not None and not pd.isna(px) and px > 0:
            val += shares * float(px)
        elif shares > 1e-8:
            missing.append(code)
    if missing:
        raise ValueError(
            "持仓缺少有效估值价格，拒绝按零计价: " + ",".join(sorted(missing))
        )
    return val


def refresh_open_nav(
    state: PortfolioState,
    *,
    as_of_date: str,
    price_row: pd.Series | dict[str, float],
) -> tuple[PortfolioState, bool]:
    """按指定日开盘价锁定日内回撤基准（每个交易日至多更新一次）。"""
    if state.open_nav_date == as_of_date:
        return state, False
    series = pd.Series(price_row) if isinstance(price_row, dict) else price_row
    try:
        val = _portfolio_value_at_prices(state, series)
    except ValueError:
        return state, False
    if val <= 0:
        return state, False
    state.open_nav = val
    state.open_nav_date = as_of_date
    return state, True


def refresh_open_nav_from_prices(
    state: PortfolioState,
    prices: pd.DataFrame,
    as_of: pd.Timestamp | str,
    *,
    price_col: str = "open",
) -> tuple[PortfolioState, bool]:
    """用日线 open 列刷新当日 open_nav。"""
    as_key = pd.Timestamp(as_of).strftime("%Y-%m-%d")
    if state.open_nav_date == as_key:
        return state, False
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    day = frame[frame["date"] == pd.Timestamp(as_of)]
    if day.empty:
        return state, False
    day = day.drop_duplicates("code", keep="last")
    px = day.set_index("code")[price_col].copy()
    for code in state.holdings:
        current = px.get(code)
        if current is not None and not pd.isna(current) and current > 0:
            continue
        history = frame[
            (frame["code"] == code) & (frame["date"] < pd.Timestamp(as_of))
        ]["close"].dropna()
        history = history[history > 0]
        if not history.empty:
            px.loc[code] = float(history.iloc[-1])
    return refresh_open_nav(state, as_of_date=as_key, price_row=px)


def refresh_open_nav_from_quotes(
    state: PortfolioState,
    quotes: dict,
    as_of_date: str,
) -> tuple[PortfolioState, bool]:
    """用实时行情今开刷新当日 open_nav；严禁退化为现价。"""
    if state.open_nav_date == as_of_date:
        return state, False
    px: dict[str, float] = {}
    for code in state.holdings:
        q = quotes.get(code)
        if q is None:
            continue
        raw = getattr(q, "open_price", None)
        if raw is not None and raw > 0:
            px[code] = float(raw)
    if not px:
        return state, False
    return refresh_open_nav(state, as_of_date=as_of_date, price_row=px)


def ensure_today_open_nav(
    state: PortfolioState,
    today: str,
    *,
    prices: pd.DataFrame | None = None,
    quotes: dict | None = None,
) -> tuple[PortfolioState, bool]:
    """确保 open_nav 已按当日开盘价锁定（先日线，再实时）。"""
    if state.open_nav_date == today:
        return state, False
    if prices is not None:
        state, ok = refresh_open_nav_from_prices(state, prices, today)
        if ok:
            return state, True
    if quotes is not None:
        state, ok = refresh_open_nav_from_quotes(state, quotes, today)
        if ok:
            return state, True
    return state, False


def mark_to_market(
    state: PortfolioState,
    prices: pd.DataFrame,
    as_of: pd.Timestamp,
    *,
    price_col: str = "close",
) -> PortfolioState:
    """按收盘价更新 NAV（不改变持仓股数）。"""
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    eligible = frame[frame["date"] <= pd.Timestamp(as_of)].sort_values("date")
    if eligible.empty:
        return state
    px: dict[str, float] = {}
    for code in state.holdings:
        history = eligible.loc[eligible["code"] == code, price_col].dropna()
        history = history[history > 0]
        if not history.empty:
            px[code] = float(history.iloc[-1])
    px = pd.Series(px, dtype=float)
    state.nav = _portfolio_value_at_prices(state, px)
    return state


def apply_daily_rebalance_detailed(
    state: PortfolioState,
    prices: pd.DataFrame,
    target_weights: pd.DataFrame,
    cost_model: CostModel,
) -> RebalanceExecutionResult:
    """若存在未执行的调仓信号，在决策日当日开盘价模拟成交。

    target_weights 的 date 为决策日；因子仍基于上一已收盘交易日数据计算。
    执行价取 decision_date 的 open（09:30 前后）。

    Returns:
        (更新后的状态, 成交明细 DataFrame)
    """
    if target_weights.empty:
        return RebalanceExecutionResult(state, pd.DataFrame(), pd.DataFrame())

    tw = target_weights.copy()
    tw["date"] = pd.to_datetime(tw["date"])
    decision_date = tw["date"].max()
    decision_key = decision_date.strftime("%Y-%m-%d")
    snapshot_signal_date = (
        pd.to_datetime(tw["signal_date"])[tw["date"] == decision_date].max()
        if "signal_date" in tw.columns
        else decision_date
    )
    snapshot_signal_key = pd.Timestamp(snapshot_signal_date).strftime("%Y-%m-%d")
    if state.last_signal_date == decision_key:
        latest = prices["date"].max()
        state = mark_to_market(state, prices, latest)
        return RebalanceExecutionResult(state, pd.DataFrame(), pd.DataFrame())

    execute_date = decision_date

    prices = prices.copy()
    prices["date"] = pd.to_datetime(prices["date"])
    if execute_date not in set(prices["date"]):
        return RebalanceExecutionResult(state, pd.DataFrame(), pd.DataFrame())

    # 信号日收盘估值
    prev_dates = sorted(prices.loc[prices["date"] < execute_date, "date"].unique())
    if prev_dates:
        state = mark_to_market(state, prices, prev_dates[-1])

    exec_day = prices[prices["date"] == execute_date].drop_duplicates(
        "code", keep="last"
    )
    exec_indexed = exec_day.set_index("code")
    raw_open_px = exec_indexed["open"].copy()
    if "open_verified" in exec_indexed.columns:
        verified_flag = exec_indexed["open_verified"].fillna(False).astype(bool)
    else:
        # 历史正式日线默认可信；实时补价必须显式携带 open_verified。
        verified_flag = pd.Series(True, index=exec_indexed.index, dtype=bool)
    valid_raw_open = raw_open_px.notna() & raw_open_px.gt(0)
    verified_open = verified_flag & valid_raw_open
    open_px = raw_open_px.copy()
    # 停牌时数据源可能完全不返回当日行；用最近有效收盘价估值，但仍不可成交。
    for code in state.holdings:
        px = open_px.get(code)
        if px is not None and not pd.isna(px) and px > 0:
            continue
        history = prices[
            (prices["code"] == code) & (prices["date"] < execute_date)
        ]["close"].dropna()
        if not history.empty and float(history.iloc[-1]) > 0:
            open_px.loc[code] = float(history.iloc[-1])
    tradeable = BacktestEngine._infer_tradeable(prices)
    t_day = (
        tradeable[tradeable["date"] == execute_date]
        .drop_duplicates("code", keep="last")
        .set_index("code")["tradeable"]
    )
    t_day = t_day & verified_open.reindex(t_day.index).fillna(False)
    close_prev = prices[prices["date"] == prev_dates[-1]] if prev_dates else exec_day
    open_gap = {}
    if prev_dates:
        c0 = close_prev.set_index("code")["close"]
        open_gap = (open_px / c0 - 1.0).to_dict()
    is_limit_up = {c: (open_gap.get(c, 0) or 0) >= 0.099 for c in open_px.index}
    is_limit_down = {c: (open_gap.get(c, 0) or 0) <= -0.099 for c in open_px.index}

    port_val = _portfolio_value_at_prices(state, open_px)
    if port_val <= 0:
        port_val = state.nav

    tgt = tw[tw["date"] == decision_date].set_index("code")["weight"]
    codes = sorted(set(state.holdings) | set(tgt.index) | set(open_px.index))
    current_w = pd.Series(0.0, index=codes)
    for code in codes:
        sh = state.holdings.get(code, 0.0)
        px = open_px.get(code)
        if px and not pd.isna(px) and port_val > 0:
            current_w[code] = sh * float(px) / port_val

    target_w = pd.Series(0.0, index=codes)
    for code, w in tgt.items():
        if code in target_w.index:
            target_w[code] = float(w)
    gross = target_w.sum()
    if gross > 0:
        target_w = target_w / gross
    normalized_target_w = target_w.copy()
    deferred: list[str] = []

    blocked_by_code: dict[str, bool] = {}
    blocked_reason_by_code: dict[str, str] = {}
    for code in codes:
        want_buy = target_w.get(code, 0) > current_w.get(code, 0)
        want_sell = target_w.get(code, 0) < current_w.get(code, 0)
        ok = bool(t_day.get(code, False))
        if not bool(verified_open.get(code, False)):
            status = (
                str(exec_indexed.at[code, "open_status"])
                if code in exec_indexed.index and "open_status" in exec_indexed.columns
                else "data_error"
            )
            blocked_reason_by_code[code] = status
        elif not ok:
            blocked_reason_by_code[code] = "suspended_or_restricted"
        elif want_buy and is_limit_up.get(code, False):
            blocked_reason_by_code[code] = "limit_up"
        elif want_sell and is_limit_down.get(code, False):
            blocked_reason_by_code[code] = "limit_down"
        else:
            blocked_reason_by_code[code] = ""
        blocked_by_code[code] = bool(blocked_reason_by_code[code])

    # 若目标外旧仓无法卖出，就暂缓排名较低的新买入，避免实际持仓数
    # 超过目标持仓数。优先保留已持有且仍在目标内的股票，再按排名补位。
    target_codes = [code for code in codes if target_w.get(code, 0.0) > 1e-12]
    blocked_exits = [
        code
        for code in state.holdings
        if target_w.get(code, 0.0) <= 1e-12
        and blocked_by_code.get(code, False)
    ]
    allowed_target_count = max(0, len(target_codes) - len(blocked_exits))
    if allowed_target_count < len(target_codes):
        target_rows = tw[tw["date"] == decision_date].drop_duplicates(
            "code", keep="last"
        )
        rank_by_code = (
            target_rows.set_index("code")["rank"].to_dict()
            if "rank" in target_rows.columns
            else {}
        )
        prioritized = sorted(
            target_codes,
            key=lambda code: (
                0 if current_w.get(code, 0.0) > 1e-12 else 1,
                float(rank_by_code.get(code, float("inf"))),
                code,
            ),
        )
        deferred = prioritized[allowed_target_count:]
        target_w.loc[deferred] = 0.0
        remaining_target = float(target_w.sum())
        if remaining_target > 0:
            target_w = target_w / remaining_target

    blocked_mask = pd.Series(blocked_by_code, index=codes, dtype=bool)
    planned_w = current_w.where(blocked_mask, 0.0)
    fixed_weight = float(planned_w.sum())
    desired = target_w.where(~blocked_mask, 0.0).clip(lower=0.0)
    desired_total = float(desired.sum())
    available_weight = max(0.0, 1.0 - fixed_weight)
    if desired_total > 0:
        planned_w.loc[~blocked_mask] = (
            desired.loc[~blocked_mask] * available_weight / desired_total
        )

    turnover = float((planned_w - current_w).abs().sum())
    cost = cost_model.turnover_cost(float(turnover))
    cost_amount = port_val * cost
    port_val_after_cost = port_val * (1 - cost)

    # blocked 标的严格保留原股数；只有可成交部分按扣费后的剩余资金重建。
    new_holdings: dict[str, float] = {}
    blocked_value = 0.0
    for code in codes:
        if not blocked_by_code.get(code, False):
            continue
        shares = state.holdings.get(code, 0.0)
        px = open_px.get(code)
        if shares <= 1e-8:
            continue
        new_holdings[code] = shares
        if px is not None and not pd.isna(px) and px > 0:
            blocked_value += shares * float(px)

    investable_value = max(0.0, port_val_after_cost - blocked_value)
    desired_tradable = target_w.where(~blocked_mask, 0.0).clip(lower=0.0)
    desired_tradable_total = float(desired_tradable.sum())
    if desired_tradable_total > 0:
        for code in codes:
            if blocked_by_code.get(code, False):
                continue
            px = open_px.get(code)
            if px is None or pd.isna(px) or px <= 0:
                continue
            target_val = (
                investable_value
                * float(desired_tradable.get(code, 0.0))
                / desired_tradable_total
            )
            if target_val > 1e-8:
                new_holdings[code] = target_val / float(px)

    old_holdings = dict(state.holdings)
    # 目标标的即使因缺价被阻塞、从未形成持仓，也必须留下审计记录。
    all_codes = sorted(set(old_holdings) | set(new_holdings) | set(tgt.index))
    trade_rows: list[dict] = []
    filled_rows: list[int] = []
    for code in all_codes:
        old_s = old_holdings.get(code, 0.0)
        new_s = new_holdings.get(code, 0.0)
        delta = new_s - old_s
        valuation_px = float(open_px.get(code, 0) or 0)
        raw_px = raw_open_px.get(code)
        execution_px = (
            float(raw_px)
            if bool(verified_open.get(code, False))
            and raw_px is not None
            and not pd.isna(raw_px)
            and raw_px > 0
            else None
        )
        blocked = blocked_by_code.get(code, False)
        target_shares = (
            port_val * float(target_w.get(code, 0.0)) / valuation_px
            if valuation_px > 0
            else old_s
        )
        requested_delta = target_shares - old_s
        if abs(delta) < 1e-6 and not (blocked and abs(requested_delta) >= 1e-6):
            continue
        actual_delta = 0.0 if blocked else delta
        side_basis = requested_delta if blocked else actual_delta
        side = "buy" if side_basis > 0 else "sell"
        status = "blocked" if blocked else "filled"
        trade_rows.append(
            {
                "code": code,
                "side": side,
                "shares": abs(actual_delta),
                "requested_shares": abs(requested_delta),
                "price": execution_px,
                "valuation_price": valuation_px if valuation_px > 0 else None,
                "amount": abs(actual_delta) * (execution_px or 0.0),
                "requested_amount": abs(requested_delta) * valuation_px,
                "cost": 0.0,
                "status": status,
                "block_reason": blocked_reason_by_code.get(code, ""),
                "price_source": (
                    exec_indexed.at[code, "price_source"]
                    if code in exec_indexed.index
                    and "price_source" in exec_indexed.columns
                    else ("local_daily" if execution_px is not None else None)
                ),
                "price_asof": (
                    exec_indexed.at[code, "price_asof"]
                    if code in exec_indexed.index
                    and "price_asof" in exec_indexed.columns
                    else execute_date
                ),
                "open_verified": bool(verified_open.get(code, False)),
                "fallback_sources": (
                    exec_indexed.at[code, "fallback_sources"]
                    if code in exec_indexed.index
                    and "fallback_sources" in exec_indexed.columns
                    else ""
                ),
                "signal_date": snapshot_signal_key,
                "execute_date": execute_date.strftime("%Y-%m-%d"),
            }
        )
        if status == "filled":
            filled_rows.append(len(trade_rows) - 1)

    state.holdings = {c: s for c, s in new_holdings.items() if s > 1e-6}
    holdings_value = sum(
        state.holdings[c] * float(open_px[c])
        for c in state.holdings
        if c in open_px.index and not pd.isna(open_px[c])
    )
    cash_after = port_val_after_cost - holdings_value
    if cash_after < -1e-8 * max(1.0, port_val):
        raise ValueError(
            f"调仓后现金为负：cash={cash_after:.12f}, nav_before={port_val:.12f}"
        )
    state.cash = max(0.0, cash_after)
    state.nav = _portfolio_value_at_prices(state, open_px)
    conservation_error = port_val - cost_amount - state.nav
    tolerance = 1e-8 * max(1.0, port_val)
    if abs(conservation_error) > tolerance:
        raise ValueError(
            "模拟盘资金不守恒："
            f"before={port_val:.12f}, cost={cost_amount:.12f}, "
            f"after={state.nav:.12f}, error={conservation_error:.12f}"
        )

    filled_amount = sum(trade_rows[i]["amount"] for i in filled_rows)
    for i in filled_rows:
        if filled_amount > 0:
            trade_rows[i]["cost"] = cost_amount * trade_rows[i]["amount"] / filled_amount
        trade_rows[i]["nav_before"] = float(state.cash + holdings_value + cost_amount)
        trade_rows[i]["cash_after"] = float(state.cash)
        trade_rows[i]["holdings_value_after"] = float(holdings_value)
        trade_rows[i]["nav_after"] = float(state.nav)
        trade_rows[i]["conservation_error"] = float(conservation_error)
    for row in trade_rows:
        row.setdefault("nav_before", float(port_val))
        row.setdefault("cash_after", float(state.cash))
        row.setdefault("holdings_value_after", float(holdings_value))
        row.setdefault("nav_after", float(state.nav))
        row.setdefault("conservation_error", float(conservation_error))
        row.setdefault("portfolio_turnover", float(turnover))
        row.setdefault("portfolio_cost_rate", float(cost))
    state.last_signal_date = decision_key
    state.last_execute_date = execute_date.strftime("%Y-%m-%d")
    state.open_nav = state.nav
    state.open_nav_date = execute_date.strftime("%Y-%m-%d")

    snapshot_rows: list[dict[str, Any]] = []
    for code in codes:
        risk_weight = float(tgt.get(code, 0.0))
        normalized_weight = float(normalized_target_w.get(code, 0.0))
        capacity_weight = float(target_w.get(code, 0.0))
        current_weight = float(current_w.get(code, 0.0))
        executable_weight = float(planned_w.get(code, 0.0))
        shares = float(new_holdings.get(code, 0.0))
        valuation_price = float(open_px.get(code, 0.0) or 0.0)
        postcost_weight = (
            shares * valuation_price / state.nav
            if state.nav > 0 and valuation_price > 0
            else 0.0
        )
        blocked = bool(blocked_by_code.get(code, False))
        deferred_code = code in deferred
        relevant = any(
            abs(value) > 1e-12
            for value in (
                risk_weight,
                normalized_weight,
                capacity_weight,
                current_weight,
                executable_weight,
                postcost_weight,
            )
        ) or deferred_code or blocked and abs(risk_weight - current_weight) > 1e-12
        if not relevant:
            continue
        snapshot_rows.append(
            {
                "signal_date": snapshot_signal_key,
                "execute_date": execute_date.strftime("%Y-%m-%d"),
                "code": code,
                "risk_approved_weight": risk_weight,
                "normalized_target_weight": normalized_weight,
                "capacity_adjusted_target_weight": capacity_weight,
                "pretrade_current_weight": current_weight,
                "executable_weight": executable_weight,
                "postcost_open_actual_weight": float(postcost_weight),
                "is_blocked": blocked,
                "block_reason": blocked_reason_by_code.get(code, ""),
                "is_deferred": deferred_code,
                "open_verified": bool(verified_open.get(code, False)),
                "valuation_price": valuation_price if valuation_price > 0 else None,
            }
        )
    execution_snapshots = pd.DataFrame(snapshot_rows)

    latest = prices["date"].max()
    if latest > execute_date:
        state = mark_to_market(state, prices, latest)

    trades = pd.DataFrame(trade_rows)
    return RebalanceExecutionResult(state, trades, execution_snapshots)


def apply_daily_rebalance(
    state: PortfolioState,
    prices: pd.DataFrame,
    target_weights: pd.DataFrame,
    cost_model: CostModel,
) -> tuple[PortfolioState, pd.DataFrame]:
    """兼容旧 Interface；执行行为与详细 Adapter 完全相同。"""
    result = apply_daily_rebalance_detailed(
        state,
        prices,
        target_weights,
        cost_model,
    )
    return result.state, result.trades


def _nav_history_date_key(value: str | pd.Timestamp) -> str:
    """统一 nav_history 日期为 YYYY-MM-DD（兼容带时间的旧记录）。"""
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def append_nav_history(path: Path, date: str, nav: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    date_key = _nav_history_date_key(date)
    row = pd.DataFrame([{"date": date_key, "nav": nav}])
    if path.exists():
        hist = pd.read_csv(path)
        hist["date"] = hist["date"].map(_nav_history_date_key)
        hist = hist[hist["date"] != date_key]
        hist = pd.concat([hist, row], ignore_index=True)
    else:
        hist = row
    atomic_write_csv(path, hist)
