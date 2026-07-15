"""Tushare 财务指标拉取，并按公告日滞后对齐到日频行情（PIT）。"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pandas as pd

from .codes import normalize_stock_code, to_tushare_code
from .fetchers.tushare_source import resolve_tushare_token
from .tushare_metadata import TushareMetadataClient

logger = logging.getLogger(__name__)

# 写入 prices.parquet 的盈利相关列
FINANCIAL_COLUMNS = [
    "roe",           # 净资产收益率 %
    "roa",           # 总资产收益率 %
    "gross_margin",  # 毛利率 %
    "net_margin",    # 销售净利率 %
    "eps",           # 基本每股收益 元
    "profit_yoy",    # 净利润同比增长 %
    "revenue_yoy",   # 营业收入同比增长 %
]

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
    """缓存是否缺少财务列或近期几乎全为空。"""
    if df is None or df.empty:
        return True
    missing = [c for c in FINANCIAL_COLUMNS if c not in df.columns]
    if missing:
        return True
    recent = df[df["date"] >= df["date"].max() - pd.Timedelta(days=120)]
    if recent.empty:
        return True
    for col in FINANCIAL_COLUMNS:
        if recent[col].notna().mean() < 0.05:
            return True
    return False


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

    keep = ["code", "ann_date", "end_date", *FINANCIAL_COLUMNS]
    keep = [c for c in keep if c in out.columns]
    out = out[keep].dropna(subset=["ann_date"], how="any")
    out = out.sort_values(["code", "ann_date", "end_date"]).drop_duplicates(
        subset=["code", "end_date"], keep="last"
    )
    return out.reset_index(drop=True)


def align_financials_to_daily(
    prices: pd.DataFrame,
    fin_panel: pd.DataFrame,
    *,
    announcement_lag_days: int = 1,
) -> pd.DataFrame:
    """按公告日 + 滞后将季度财务指标对齐到每个交易日（仅使用当时已披露数据）。"""
    if prices.empty:
        return prices
    out = prices.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["code"] = out["code"].astype(str).map(normalize_stock_code)

    for col in FINANCIAL_COLUMNS:
        if col in out.columns:
            out = out.drop(columns=[col])

    if fin_panel is None or fin_panel.empty:
        for col in FINANCIAL_COLUMNS:
            out[col] = np.nan
        return out

    fin = fin_panel.copy()
    fin["effective_date"] = fin["ann_date"] + pd.Timedelta(days=max(0, announcement_lag_days))
    metric_cols = [c for c in FINANCIAL_COLUMNS if c in fin.columns]

    pieces: list[pd.DataFrame] = []
    for code, grp in out.groupby("code", sort=False):
        base = grp.sort_values("date").reset_index(drop=True)
        f = fin[fin["code"] == code].sort_values("effective_date")
        if f.empty:
            pieces.append(base)
            continue
        right = f[["effective_date", *metric_cols]].rename(columns={"effective_date": "date"})
        merged = pd.merge_asof(
            base,
            right,
            on="date",
            direction="backward",
        )
        pieces.append(merged)

    return pd.concat(pieces, ignore_index=True).sort_values(["code", "date"])


def enrich_prices_with_financials(
    prices: pd.DataFrame,
    codes: list[str],
    *,
    start_date: str,
    token: Optional[str] = None,
    announcement_lag_days: int = 1,
) -> pd.DataFrame:
    """拉取财务指标并合并进日频行情。"""
    if not resolve_tushare_token(token):
        logger.warning("未配置 TUSHARE_TOKEN，跳过财务 enrichment")
        return prices

    client = TushareMetadataClient(token=token)
    if not client.available:
        logger.warning("Tushare 财务客户端不可用")
        return prices

    norm_codes = sorted({normalize_stock_code(c) for c in codes})
    logger.info("拉取财务指标 fina_indicator: %d 只, 自 %s", len(norm_codes), start_date)
    panel = fetch_fina_indicator_panel(client, norm_codes, start_date=start_date)
    if panel.empty:
        logger.warning("未获取到任何财务指标")
        return prices

    out = align_financials_to_daily(
        prices, panel, announcement_lag_days=announcement_lag_days
    )
    if "roe" in out.columns:
        covered = int(out.groupby("code")["roe"].apply(lambda s: s.notna().any()).sum())
    else:
        covered = 0
    logger.info(
        "财务指标已对齐: %d/%d 只股票至少有一条 ROE, 列=%s",
        covered,
        len(norm_codes),
        ",".join(c for c in FINANCIAL_COLUMNS if c in out.columns),
    )
    return out
