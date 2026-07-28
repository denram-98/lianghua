"""Tushare 财务指标拉取，并按公告日滞后对齐到日频行情（PIT）。"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pandas as pd

from .codes import normalize_stock_code, to_tushare_code
from .fetchers.tushare_source import resolve_tushare_token
from .financials import (
    FINANCIAL_COLUMNS,
    align_financials_to_daily as _align_financials_to_daily,
    enrich_prices_with_financials as _enrich_prices_with_financials,
    needs_financial_enrich as _needs_financial_enrich,
    normalize_financial_panel,
)
from .tushare_metadata import TushareMetadataClient

logger = logging.getLogger(__name__)

_FINA_FIELDS = (
    "ts_code,ann_date,end_date,roe,roa,grossprofit_margin,netprofit_margin,"
    "eps,netprofit_yoy,tr_yoy"
)

_COL_MAP = {
    "grossprofit_margin": "gross_margin",
    "netprofit_margin": "net_margin",
    "netprofit_yoy": "profit_yoy",
    "tr_yoy": "revenue_yoy",
}


def needs_financial_enrich(df: pd.DataFrame) -> bool:
    """兼容旧导入路径；实现位于统一财务快照 module。"""
    return _needs_financial_enrich(df)


def fetch_fina_indicator_panel(
    client: TushareMetadataClient,
    codes: list[str],
    *,
    start_date: str,
) -> pd.DataFrame:
    """拉取多只股票季度财务指标（fina_indicator）。"""
    if not client.available:
        return pd.DataFrame()

    start_s = pd.Timestamp(start_date).strftime("%Y%m%d")
    frames: list[pd.DataFrame] = []
    for i, code in enumerate(codes, 1):
        c = normalize_stock_code(code)
        try:
            raw = client._call(
                "fina_indicator",
                ts_code=to_tushare_code(c),
                start_date=start_s,
                fields=_FINA_FIELDS,
            )
        except Exception as e:
            logger.warning("[%d/%d] %s fina_indicator 失败: %s", i, len(codes), c, e)
            continue
        if raw is None or raw.empty:
            continue
        part = raw.copy()
        part["code"] = c
        frames.append(part)
        if i % 50 == 0:
            logger.info("财务指标进度 %d/%d", i, len(codes))

    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return _normalize_fina_panel(out)


def _normalize_fina_panel(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "ann_date" in out.columns:
        out["ann_date"] = pd.to_datetime(out["ann_date"], errors="coerce")
    if "end_date" in out.columns:
        out["end_date"] = pd.to_datetime(out["end_date"], errors="coerce")
    out["code"] = out["code"].astype(str).map(normalize_stock_code)

    for src, dst in _COL_MAP.items():
        if src in out.columns:
            out[dst] = pd.to_numeric(out[src], errors="coerce")
    for col in ("roe", "roa", "eps"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    return normalize_financial_panel(out, source="tushare").drop(columns=["source"])


def fetch_tushare_financial_panel(
    codes: list[str],
    *,
    start_date: str,
    token: Optional[str] = None,
) -> pd.DataFrame:
    """Tushare Adapter：获取多只股票财务指标并输出统一 panel。"""
    if not resolve_tushare_token(token):
        return pd.DataFrame()
    client = TushareMetadataClient(token=token)
    return fetch_fina_indicator_panel(client, codes, start_date=start_date)


def align_financials_to_daily(
    prices: pd.DataFrame,
    fin_panel: pd.DataFrame,
    *,
    announcement_lag_days: int = 1,
) -> pd.DataFrame:
    """兼容旧导入路径；实现位于统一财务快照 module。"""
    panel = fin_panel.copy()
    if not panel.empty and "source" not in panel.columns:
        panel["source"] = "tushare"
    return _align_financials_to_daily(
        prices, panel, announcement_lag_days=announcement_lag_days
    )


def enrich_prices_with_financials(
    prices: pd.DataFrame,
    codes: list[str],
    *,
    start_date: str,
    token: Optional[str] = None,
    announcement_lag_days: int = 1,
) -> pd.DataFrame:
    """兼容旧导入路径；优先 Tushare，无 Token 时自动使用 AkShare。"""
    return _enrich_prices_with_financials(
        prices,
        codes,
        start_date=start_date,
        token=token,
        announcement_lag_days=announcement_lag_days,
        providers=("tushare", "akshare"),
    )
