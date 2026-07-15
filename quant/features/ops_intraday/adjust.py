"""日常盘中分钟级调整（ops 专用，不依赖 research 配置）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from quant.common.config import load_ops_config, resolve_repo_path
from quant.data.codes import normalize_stock_code
from quant.data.realtime import RealtimeQuote
from quant.features.data_ingestion import build_realtime_for_monitor
from quant.features.paper_trading import (
    PortfolioState,
    append_nav_history,
    load_state,
    save_state,
)
from quant.features.portfolio_construction import make_cost_model
from quant.paper.portfolio import _portfolio_value_at_prices


def _quote_score(q: RealtimeQuote) -> float | None:
    """优先用现价相对今开涨跌；缺今开时退回实时涨跌幅。"""
    if q.price is not None and q.open_price is not None and q.open_price > 0:
        return float(q.price) / float(q.open_price) - 1.0
    if q.change_pct is not None:
        raw = float(q.change_pct)
        return raw / 100.0 if abs(raw) > 1 else raw
    return None


def _normalise_weights(weights: pd.Series, *, target_gross: float) -> pd.Series:
    weights = weights.clip(lower=0.0)
    gross = float(weights.sum())
    if gross <= 0:
        return weights
    return weights / gross * float(target_gross)


def _current_weights_from_state(
    state: PortfolioState,
    quotes: dict[str, RealtimeQuote],
) -> pd.Series:
    prices = {
        code: float(q.price)
        for code, q in quotes.items()
        if q.price is not None and float(q.price) > 0
    }
    price_row = pd.Series(prices)
    port_val = _portfolio_value_at_prices(state, price_row)
    rows: dict[str, float] = {}
    if port_val <= 0:
        return pd.Series(dtype=float)
    for code, shares in state.holdings.items():
        px = prices.get(code)
        if px is not None and px > 0:
            rows[normalize_stock_code(code)] = float(shares) * px / port_val
    return pd.Series(rows, dtype=float)


def build_intraday_target_weights(
    base_weights: pd.DataFrame,
    quotes: dict[str, RealtimeQuote],
    *,
    signal_time: datetime,
    cfg: dict,
    current_weights: pd.Series | None = None,
) -> pd.DataFrame:
    """基于实时分钟变化，对盘前目标权重做轻量日内覆盖。"""
    if base_weights.empty and (current_weights is None or current_weights.empty):
        return pd.DataFrame(columns=["date", "code", "weight", "base_weight", "score", "action"])

    signal_cfg = cfg.get("signal", {})
    boost_above = float(signal_cfg.get("boost_above", 0.01))
    reduce_below = float(signal_cfg.get("reduce_below", -0.01))
    exit_below = float(signal_cfg.get("exit_below", -0.03))
    boost_scale = float(signal_cfg.get("boost_scale", 0.20))
    reduce_scale = float(signal_cfg.get("reduce_scale", 0.50))
    target_gross = float(signal_cfg.get("target_gross", 1.0))

    base = pd.Series(dtype=float)
    if not base_weights.empty:
        frame = base_weights.copy()
        frame["code"] = frame["code"].astype(str).map(normalize_stock_code)
        base = frame.groupby("code")["weight"].last().astype(float)

    if current_weights is not None and bool(cfg.get("include_current_holdings", True)):
        current = current_weights.copy()
        current.index = current.index.astype(str).map(normalize_stock_code)
        base = pd.concat([base, current[~current.index.isin(base.index)]])

    codes = sorted(set(base.index) | set(quotes))
    adjusted = base.reindex(codes).fillna(0.0).astype(float)
    base_out = adjusted.copy()
    scores: dict[str, float | None] = {}
    actions: dict[str, str] = {}

    for code in codes:
        q = quotes.get(code)
        score = _quote_score(q) if q is not None else None
        scores[code] = score
        action = "hold"
        if score is None:
            actions[code] = "no_quote"
            continue
        if score <= exit_below:
            adjusted.loc[code] = 0.0
            action = "exit"
        elif score <= reduce_below:
            adjusted.loc[code] = adjusted.loc[code] * max(0.0, 1.0 - reduce_scale)
            action = "reduce"
        elif score >= boost_above:
            adjusted.loc[code] = adjusted.loc[code] * (1.0 + boost_scale)
            action = "boost"
        actions[code] = action

    adjusted = _normalise_weights(adjusted, target_gross=target_gross)
    rows = []
    ts = pd.Timestamp(signal_time)
    for code in codes:
        weight = float(adjusted.loc[code])
        if weight <= 1e-10 and float(base_out.loc[code]) <= 1e-10:
            continue
        rows.append(
            {
                "date": ts,
                "code": code,
                "weight": weight,
                "base_weight": float(base_out.loc[code]),
                "score": scores.get(code),
                "action": actions.get(code, "hold"),
            }
        )
    return pd.DataFrame(rows)


def apply_intraday_rebalance(
    state: PortfolioState,
    target_weights: pd.DataFrame,
    quotes: dict[str, RealtimeQuote],
    *,
    signal_time: datetime,
    min_turnover: float = 0.0,
) -> tuple[PortfolioState, pd.DataFrame]:
    """用实时价把日内目标权重应用到仿真持仓。"""
    if target_weights.empty:
        return state, pd.DataFrame()

    prices = {
        code: float(q.price)
        for code, q in quotes.items()
        if q.price is not None and float(q.price) > 0
    }
    if not prices:
        return state, pd.DataFrame()

    price_row = pd.Series(prices)
    port_val = _portfolio_value_at_prices(state, price_row)
    if port_val <= 0:
        port_val = state.nav

    tw = target_weights.copy()
    tw["code"] = tw["code"].astype(str).map(normalize_stock_code)
    target_w = tw.groupby("code")["weight"].last().astype(float)
    codes = sorted(set(state.holdings) | set(target_w.index) | set(prices))

    current_w = pd.Series(0.0, index=codes)
    for code in codes:
        shares = float(state.holdings.get(code, 0.0))
        px = prices.get(code)
        if px is not None and px > 0 and port_val > 0:
            current_w.loc[code] = shares * px / port_val

    target_w = target_w.reindex(codes).fillna(0.0)
    gross = float(target_w.sum())
    if gross > 0:
        target_w = target_w / gross

    turnover = float((target_w - current_w).abs().sum())
    if turnover < float(min_turnover):
        return state, pd.DataFrame()

    cost_model = make_cost_model()
    cost = cost_model.turnover_cost(turnover)
    port_val_after_cost = port_val * (1.0 - cost)

    new_holdings: dict[str, float] = {}
    for code in codes:
        px = prices.get(code)
        weight = float(target_w.loc[code])
        if px is None or px <= 0 or weight <= 1e-10:
            continue
        new_holdings[code] = port_val_after_cost * weight / px

    rows: list[dict] = []
    execute_ts = pd.Timestamp(signal_time)
    for code in sorted(set(state.holdings) | set(new_holdings)):
        old_s = float(state.holdings.get(code, 0.0))
        new_s = float(new_holdings.get(code, 0.0))
        delta = new_s - old_s
        if abs(delta) < 1e-6:
            continue
        px = float(prices.get(code, 0.0))
        rows.append(
            {
                "code": code,
                "side": "buy" if delta > 0 else "sell",
                "shares": abs(delta),
                "price": px,
                "amount": abs(delta) * px,
                "status": "filled" if px > 0 else "blocked",
                "signal_date": execute_ts.isoformat(),
                "execute_date": execute_ts.isoformat(),
                "kind": "intraday_adjust",
            }
        )

    state.holdings = {c: s for c, s in new_holdings.items() if s > 1e-6}
    state.cash = max(
        0.0,
        port_val_after_cost
        - sum(state.holdings[c] * prices[c] for c in state.holdings if c in prices),
    )
    state.nav = _portfolio_value_at_prices(state, price_row)
    state.last_signal_date = execute_ts.isoformat()
    state.last_execute_date = execute_ts.isoformat()
    return state, pd.DataFrame(rows)


def _latest_target_weights(daily_root: Path, day: str) -> pd.DataFrame:
    target_path = daily_root / day / "target_weights.csv"
    if not target_path.exists():
        return pd.DataFrame(columns=["date", "code", "weight"])
    out = pd.read_csv(target_path)
    out["code"] = out["code"].astype(str).map(normalize_stock_code)
    return out


def _within_cooldown(report_dir: Path, now: datetime, minutes: float) -> bool:
    if minutes <= 0 or not report_dir.exists():
        return False
    latest: Path | None = None
    for path in report_dir.glob("intraday_target_weights_*.csv"):
        if latest is None or path.stat().st_mtime > latest.stat().st_mtime:
            latest = path
    if latest is None:
        return False
    age = now - datetime.fromtimestamp(latest.stat().st_mtime)
    return age < timedelta(minutes=minutes)


def run_intraday_adjustment(
    *,
    apply: bool = False,
    force: bool = False,
    now: datetime | None = None,
    ops: dict | None = None,
) -> int:
    """生成/应用日常盘中分钟级调整。"""
    now = now or datetime.now()
    ops = ops if ops is not None else load_ops_config()
    cfg = ops.get("intraday_adjust", {})
    if not cfg.get("enabled", False) and not force:
        print("[日内调整] 未启用（ops.yaml intraday_adjust.enabled=false）")
        return 0

    paths = ops.get("paths", {})
    day = now.strftime("%Y-%m-%d")
    daily_root = resolve_repo_path(paths.get("daily_reports", "final work/reports/daily"))
    report_dir = daily_root / day
    report_dir.mkdir(parents=True, exist_ok=True)

    exec_cfg = cfg.get("execution", {})
    cooldown = float(exec_cfg.get("cooldown_minutes", 5))
    if not force and _within_cooldown(report_dir, now, cooldown):
        print(f"[日内调整] 距上次建议不足 {cooldown:g} 分钟，跳过")
        return 0

    state_path = resolve_repo_path(
        paths.get("paper_state", "final work/reports/paper/portfolio_state.json")
    )
    nav_hist_path = resolve_repo_path(
        paths.get("nav_history", "final work/reports/paper/nav_history.csv")
    )
    state = load_state(state_path)
    base = _latest_target_weights(daily_root, day)
    current_weights = pd.Series(dtype=float)

    codes = set(base["code"].astype(str).map(normalize_stock_code)) if not base.empty else set()
    codes.update(normalize_stock_code(c) for c in state.holdings)
    if not codes:
        print("[日内调整] 无盘前目标权重且无持仓，跳过")
        return 0

    manager = build_realtime_for_monitor(ops=ops)
    quotes_list = manager.get_quotes(sorted(codes))
    quotes = {q.code: q for q in quotes_list}
    current_weights = _current_weights_from_state(state, quotes)

    target = build_intraday_target_weights(
        base,
        quotes,
        signal_time=now,
        cfg=cfg,
        current_weights=current_weights,
    )
    stamp = now.strftime("%H%M%S")
    target_path = report_dir / f"intraday_target_weights_{stamp}.csv"
    target.to_csv(target_path, index=False)

    print(
        f"[日内调整] 生成 {len(target)} 条目标权重 → {target_path}"
        f"（apply={apply or bool(exec_cfg.get('apply_to_paper', False))}）"
    )
    if target.empty:
        return 0

    do_apply = apply or bool(exec_cfg.get("apply_to_paper", False))
    if not do_apply:
        return 0

    min_turnover = float(exec_cfg.get("min_turnover", 0.02))
    state, trades = apply_intraday_rebalance(
        state,
        target,
        quotes,
        signal_time=now,
        min_turnover=min_turnover,
    )
    if trades.empty:
        print(f"[日内调整] 换手低于阈值 {min_turnover:.2%} 或无有效成交，未改持仓")
        return 0

    save_state(state_path, state)
    append_nav_history(nav_hist_path, day, state.nav)
    trades_path = report_dir / f"intraday_trades_{stamp}.csv"
    trades.to_csv(trades_path, index=False)
    print(f"[日内调整] 成交 {len(trades)} 笔 → {trades_path}")
    print(f"[日内调整] NAV={state.nav:.6f} 持仓={len(state.holdings)} → {state_path}")
    return 0
