"""分钟/小时线聚合为日线（供回测与因子模块复用）。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .codes import normalize_stock_code


def is_intraday_prices(prices: pd.DataFrame, *, min_bars: int = 2) -> bool:
    """判断是否为 intraday 缓存（同一 code+自然日有多根 bar）。"""
    if prices.empty or "date" not in prices.columns:
        return False
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    if not ((frame["date"].dt.hour != 0) | (frame["date"].dt.minute != 0)).any():
        day_counts = frame.groupby(["code", frame["date"].dt.normalize()]).size()
        return bool((day_counts >= min_bars).any())
    return True


def require_daily_prices(
    prices: pd.DataFrame,
    *,
    context: str = "日线计算",
) -> None:
    """拒绝同一股票在同一自然日出现多根 bar，防止按行误算交易日窗口。"""
    if prices.empty:
        return
    missing = {"date", "code"} - set(prices.columns)
    if missing:
        raise ValueError(f"{context}缺少必要行情列: {sorted(missing)}")

    frame = prices[["date", "code"]].copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="raise")
    frame["session"] = frame["date"].dt.normalize()
    counts = frame.groupby(["code", "session"], observed=True).size()
    intraday = counts[counts > 1]
    if intraday.empty:
        return

    code, session = intraday.index[0]
    raise ValueError(
        f"{context}要求每只股票每个交易日仅一行日线数据；"
        f"检测到 {code} 在 {session.date()} 有 {int(intraday.iloc[0])} 根 bar。"
        "请启用 data.aggregate_intraday_to_daily 后重新加载数据。"
    )


def trim_incomplete_latest_sessions(
    prices: pd.DataFrame,
    *,
    min_cross_section_ratio: float = 0.90,
    baseline_sessions: int = 252,
) -> pd.DataFrame:
    """裁掉缓存末尾股票数骤降的不完整交易日，保留最后一个完整截面。"""
    if prices.empty:
        return prices
    out = prices.copy()
    out["date"] = pd.to_datetime(out["date"])
    counts = out.groupby(out["date"].dt.normalize())["code"].nunique().sort_index()
    recent = counts.tail(max(1, int(baseline_sessions)))
    baseline = int(recent.max())
    threshold = max(1, int(np.ceil(baseline * float(min_cross_section_ratio))))
    complete = counts[counts >= threshold]
    if complete.empty:
        raise ValueError(
            f"没有交易日达到截面完整率门禁: threshold={threshold}, baseline={baseline}"
        )
    last_complete = complete.index.max()
    return out[out["date"].dt.normalize() <= last_complete].reset_index(drop=True)


def _join_lineage(values: pd.Series) -> str:
    names: list[str] = []
    for value in values.dropna().astype(str):
        names.extend(part.strip() for part in value.split(",") if part.strip())
    return ",".join(dict.fromkeys(names))


def aggregate_intraday_to_daily(prices: pd.DataFrame) -> pd.DataFrame:
    """将 5/15/30/60 分钟线聚合为日线 OHLCV（与现有因子/回测兼容）。"""
    if prices.empty:
        return prices

    frame = prices.copy()
    frame["code"] = frame["code"].astype(str).map(normalize_stock_code)
    frame["date"] = pd.to_datetime(frame["date"])
    frame["session"] = frame["date"].dt.normalize()
    frame = frame.sort_values(["code", "date"])

    spec: dict[str, tuple[str, str]] = {
        "open": ("open", "first"),
        "high": ("high", "max"),
        "low": ("low", "min"),
        "close": ("close", "last"),
        "volume": ("volume", "sum"),
        "amount": ("amount", "sum"),
    }
    for col in ("adj_factor", "is_st", "industry"):
        if col in frame.columns:
            spec[col] = (col, "last")
    if "is_suspended" in frame.columns:
        spec["is_suspended"] = ("is_suspended", "max")
    for col in ("price_source", "status_source", "fallback_sources"):
        if col in frame.columns:
            spec[col] = (col, _join_lineage)

    use = {k: v for k, v in spec.items() if v[0] in frame.columns}
    daily = frame.groupby(["code", "session"], as_index=False).agg(**use)
    daily = daily.rename(columns={"session": "date"})

    if "adj_factor" not in daily.columns:
        daily["adj_factor"] = 1.0
    if "is_st" not in daily.columns:
        daily["is_st"] = False
    if "is_suspended" not in daily.columns:
        daily["is_suspended"] = False
    if "industry" not in daily.columns:
        daily["industry"] = "UNKNOWN"

    return daily.reset_index(drop=True)
