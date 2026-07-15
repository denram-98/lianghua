"""分钟/小时线聚合为日线（供回测与因子模块复用）。"""
from __future__ import annotations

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
