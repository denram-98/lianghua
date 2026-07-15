"""数据源优先级策略：Tushare 主源，AkShare 备用。"""
from __future__ import annotations

import logging
from typing import List, Optional

from .fetchers.tushare_source import resolve_tushare_token

logger = logging.getLogger(__name__)

# 日线行情拉取顺序（efinance 为最后兜底）
DEFAULT_DAILY_SOURCES: List[str] = ["tushare", "akshare", "efinance"]
PRIMARY_DAILY_SOURCES: List[str] = ["tushare", "akshare"]

# 回测推荐：仅 BaoStock 历史日线（免费稳定）
BACKTEST_DAILY_SOURCES: List[str] = ["baostock"]

# 实时行情：Tushare / AkShare 优先，免费源兜底
DEFAULT_REALTIME_PRIORITY: str = "tushare,akshare_em,akshare_sina,efinance,tencent"

_CANONICAL_ORDER = ("tushare", "baostock", "akshare", "efinance")


def normalize_daily_sources(
    sources: Optional[List[str]] = None,
    *,
    tushare_token: Optional[str] = None,
    ensure_akshare_backup: bool = True,
) -> List[str]:
    """整理日线数据源列表：tushare → baostock → akshare → efinance，并可保证含 AkShare 备用。"""
    raw = [s.lower().strip() for s in (sources or DEFAULT_DAILY_SOURCES) if s and str(s).strip()]
    ordered: list[str] = []
    for name in _CANONICAL_ORDER:
        if name in raw and name not in ordered:
            ordered.append(name)
    for name in raw:
        if name not in ordered and name in _CANONICAL_ORDER:
            ordered.append(name)
        elif name not in ordered:
            logger.warning("未知日线数据源 %s，已忽略", name)

    if ensure_akshare_backup and "akshare" not in ordered:
        if "tushare" in ordered:
            ordered.insert(1, "akshare")
        else:
            ordered.insert(0, "akshare")

    token = resolve_tushare_token(tushare_token)
    if "tushare" in ordered and not token:
        logger.warning(
            "未配置 TUSHARE_TOKEN：日线将跳过 Tushare，由 %s 接管",
            ordered[1] if len(ordered) > 1 else "akshare",
        )
        ordered = [s for s in ordered if s != "tushare"]
        if ensure_akshare_backup and "akshare" not in ordered:
            ordered.insert(0, "akshare")

    if not ordered:
        ordered = ["akshare"]
    return ordered


def normalize_realtime_priority(
    priority: Optional[str] = None,
    *,
    tushare_token: Optional[str] = None,
) -> str:
    """整理实时行情源顺序；无 Token 时去掉 tushare。"""
    raw = (priority or DEFAULT_REALTIME_PRIORITY).strip()
    keys = [k.strip().lower() for k in raw.split(",") if k.strip()]
    token = resolve_tushare_token(tushare_token)
    if not token:
        keys = [k for k in keys if k != "tushare"]
    if not keys:
        keys = ["akshare_em", "akshare_sina", "efinance"]
    return ",".join(keys)
