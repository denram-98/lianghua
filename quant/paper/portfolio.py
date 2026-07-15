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
    for code, shares in state.holdings.items():
        px = price_row.get(code)
        if px is not None and not pd.isna(px) and px > 0:
            val += shares * float(px)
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
    val = _portfolio_value_at_prices(state, series)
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
    px = day.set_index("code")[price_col]
    return refresh_open_nav(state, as_of_date=as_key, price_row=px)


def refresh_open_nav_from_quotes(
    state: PortfolioState,
    quotes: dict,
    as_of_date: str,
) -> tuple[PortfolioState, bool]:
    """用实时行情今开（缺省用现价）刷新当日 open_nav。"""
    if state.open_nav_date == as_of_date:
        return state, False
    px: dict[str, float] = {}
    for code in state.holdings:
        q = quotes.get(code)
        if q is None:
            continue
        raw = getattr(q, "open_price", None) or getattr(q, "price", None)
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
    day = prices[prices["date"] == as_of]
    if day.empty:
        return state
    px = day.set_index("code")[price_col]
    state.nav = _portfolio_value_at_prices(state, px)
    return state


def apply_daily_rebalance(
    state: PortfolioState,
    prices: pd.DataFrame,
    target_weights: pd.DataFrame,
    cost_model: CostModel,
) -> tuple[PortfolioState, pd.DataFrame]:
    """若存在未执行的调仓信号，在决策日当日开盘价模拟成交。

    target_weights 的 date 为决策日；因子仍基于上一已收盘交易日数据计算。
    执行价取 decision_date 的 open（09:30 前后）。

    Returns:
        (更新后的状态, 成交明细 DataFrame)
    """
    if target_weights.empty:
        return state, pd.DataFrame()

    tw = target_weights.copy()
    tw["date"] = pd.to_datetime(tw["date"])
    decision_date = tw["date"].max()
    decision_key = decision_date.strftime("%Y-%m-%d")
    if state.last_signal_date == decision_key:
        latest = prices["date"].max()
        state = mark_to_market(state, prices, latest)
        return state, pd.DataFrame()

    execute_date = decision_date

    prices = prices.copy()
    prices["date"] = pd.to_datetime(prices["date"])
    if execute_date not in set(prices["date"]):
        return state, pd.DataFrame()

    # 信号日收盘估值
    prev_dates = sorted(prices.loc[prices["date"] < execute_date, "date"].unique())
    if prev_dates:
        state = mark_to_market(state, prices, prev_dates[-1])

    exec_day = prices[prices["date"] == execute_date]
    open_px = exec_day.set_index("code")["open"]
    tradeable = BacktestEngine._infer_tradeable(prices)
    t_day = tradeable[tradeable["date"] == execute_date].set_index("code")["tradeable"]
    close_prev = prices[prices["date"] == prev_dates[-1]] if prev_dates else exec_day
    ret_row = {}
    if prev_dates:
        c0 = close_prev.set_index("code")["close"]
        c1 = exec_day.set_index("code")["close"]
        ret_row = (c1 / c0 - 1.0).to_dict()
    is_limit_up = {c: (ret_row.get(c, 0) or 0) >= 0.099 for c in open_px.index}
    is_limit_down = {c: (ret_row.get(c, 0) or 0) <= -0.099 for c in open_px.index}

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

    executed_w = target_w.copy()
    trade_rows: list[dict] = []
    for code in codes:
        want_buy = target_w.get(code, 0) > current_w.get(code, 0)
        want_sell = target_w.get(code, 0) < current_w.get(code, 0)
        ok = bool(t_day.get(code, False))
        blocked = (not ok) or (want_buy and is_limit_up.get(code, False)) or (
            want_sell and is_limit_down.get(code, False)
        )
        if blocked:
            executed_w[code] = current_w.get(code, 0)
        else:
            executed_w[code] = target_w.get(code, 0)

    gross = executed_w.sum()
    if gross > 0:
        executed_w = executed_w / gross

    turnover = (executed_w - current_w).abs().sum()
    cost = cost_model.turnover_cost(float(turnover))
    port_val_after_cost = port_val * (1 - cost)

    new_holdings: dict[str, float] = {}
    for code in codes:
        w = executed_w.get(code, 0.0)
        px = open_px.get(code)
        if w <= 1e-8 or px is None or pd.isna(px) or px <= 0:
            continue
        target_val = port_val_after_cost * w
        new_holdings[code] = target_val / float(px)

    old_holdings = dict(state.holdings)
    all_codes = sorted(set(old_holdings) | set(new_holdings))
    for code in all_codes:
        old_s = old_holdings.get(code, 0.0)
        new_s = new_holdings.get(code, 0.0)
        delta = new_s - old_s
        if abs(delta) < 1e-6:
            continue
        px = float(open_px.get(code, 0) or 0)
        side = "buy" if delta > 0 else "sell"
        status = "filled"
        if code in codes:
            want_buy = target_w.get(code, 0) > current_w.get(code, 0)
            want_sell = target_w.get(code, 0) < current_w.get(code, 0)
            ok = bool(t_day.get(code, False))
            blocked = (not ok) or (want_buy and is_limit_up.get(code, False)) or (
                want_sell and is_limit_down.get(code, False)
            )
            if blocked:
                status = "blocked"
        trade_rows.append(
            {
                "code": code,
                "side": side,
                "shares": abs(delta),
                "price": px,
                "amount": abs(delta) * px,
                "status": status,
                "signal_date": decision_key,
                "execute_date": execute_date.strftime("%Y-%m-%d"),
            }
        )

    state.holdings = {c: s for c, s in new_holdings.items() if s > 1e-6}
    state.cash = max(0.0, port_val_after_cost - sum(
        state.holdings[c] * float(open_px[c])
        for c in state.holdings
        if c in open_px.index and not pd.isna(open_px[c])
    ))
    state.nav = _portfolio_value_at_prices(state, open_px)
    state.last_signal_date = decision_key
    state.last_execute_date = execute_date.strftime("%Y-%m-%d")
    state.open_nav = state.nav
    state.open_nav_date = execute_date.strftime("%Y-%m-%d")

    latest = prices["date"].max()
    if latest > execute_date:
        state = mark_to_market(state, prices, latest)

    trades = pd.DataFrame(trade_rows)
    return state, trades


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
