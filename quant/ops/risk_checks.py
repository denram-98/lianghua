"""盘中风控检查（供 monitor 与测试复用）。"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from quant.data.codes import normalize_stock_code
from quant.paper.portfolio import PortfolioState


def _stock_label(code: str, quotes: dict) -> str:
    q = quotes.get(code)
    name = (q.name or "").strip() if q else ""
    return f"{code} {name}" if name else code


def _quote_age_seconds(q, now: datetime) -> int | None:
    if q is None or q.asof is None:
        return None
    return int((now - pd.Timestamp(q.asof).to_pydatetime()).total_seconds())


def portfolio_mtm(state: PortfolioState, quotes: dict) -> tuple[float, dict[str, float]]:
    values: dict[str, float] = {}
    total = state.cash
    for code, shares in state.holdings.items():
        q = quotes.get(code)
        px = q.price if q and q.price else None
        if px is None:
            continue
        v = shares * float(px)
        values[code] = v
        total += v
    return total, values


def check_risk(
    state: PortfolioState,
    quotes: dict,
    target_weights: pd.DataFrame | None,
    *,
    max_drawdown: float,
    max_single: float,
    max_industry: float,
    weight_drift_threshold: float,
    quote_stale_seconds: float,
) -> dict:
    alerts: list[str] = []
    now = datetime.now()
    nav, pos_values = portfolio_mtm(state, quotes)

    open_nav = state.open_nav or state.nav or nav
    intraday_dd = (nav - open_nav) / open_nav if open_nav > 0 else 0.0

    dd_limit_label = "亏损即告警" if max_drawdown <= 0 else f"{-max_drawdown:.2%}"
    dd_triggered = intraday_dd < 0 if max_drawdown <= 0 else intraday_dd <= -max_drawdown
    if dd_triggered:
        alerts.append(
            f"回撤 {intraday_dd:.2%}｜NAV {nav:.4f}←{open_nav:.4f}｜限 {dd_limit_label}"
        )

    missing_quote = [
        code
        for code in state.holdings
        if code not in quotes or not quotes[code].price
    ]
    if missing_quote:
        shown = "、".join(_stock_label(c, quotes) for c in missing_quote[:5])
        extra = f" 等{len(missing_quote)}只" if len(missing_quote) > 5 else ""
        alerts.append(f"无行情 {shown}{extra}｜持仓未计入市值")

    weights: dict[str, float] = {}
    if nav > 0:
        for code, v in pos_values.items():
            w = v / nav
            weights[code] = w
            if w > max_single + 1e-6:
                excess = w - max_single
                alerts.append(
                    f"单票 {_stock_label(code, quotes)} {w:.2%}"
                    f"｜上限 {max_single:.2%}｜超 {excess:+.2%}"
                )

    stale_codes = []
    for code, q in quotes.items():
        age = _quote_age_seconds(q, now)
        if age is None or age > quote_stale_seconds:
            stale_codes.append(code)
    if stale_codes:
        parts: list[str] = []
        for code in stale_codes[:5]:
            age = _quote_age_seconds(quotes.get(code), now)
            parts.append(f"{code}{age}s" if age is not None else f"{code}无戳")
        extra = f" 等{len(stale_codes)}只" if len(stale_codes) > 5 else ""
        alerts.append(
            f"行情过期(>{int(quote_stale_seconds)}s) {'、'.join(parts)}{extra}"
        )

    if target_weights is not None and not target_weights.empty and nav > 0:
        tw = target_weights.copy()
        tw["code"] = tw["code"].astype(str).map(normalize_stock_code)
        tgt = tw.set_index("code")["weight"].to_dict()
        for code, tw in tgt.items():
            aw = weights.get(code, 0.0)
            delta = aw - tw
            if abs(delta) > weight_drift_threshold:
                direction = "超重" if delta > 0 else "欠配"
                alerts.append(
                    f"偏离 {_stock_label(code, quotes)} {direction} {abs(delta):.2%}"
                    f"｜现 {aw:.2%} / 标 {tw:.2%}"
                )

    return {
        "nav": nav,
        "open_nav": open_nav,
        "open_nav_date": state.open_nav_date,
        "intraday_drawdown": intraday_dd,
        "max_position": max(weights.values()) if weights else 0.0,
        "n_holdings": len(state.holdings),
        "alerts": alerts,
        "weights": weights,
    }
