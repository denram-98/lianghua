"""股票元数据：ST、行业、停牌推断（供 RealDataLoader / 缓存修复使用）。"""
from __future__ import annotations

import logging
import re
from typing import Optional

import pandas as pd

from .codes import normalize_stock_code

logger = logging.getLogger(__name__)

_ST_NAME_RE = re.compile(r"^\*?ST|ST\*|退市", re.IGNORECASE)


def metadata_needs_refresh(df: pd.DataFrame, *, unknown_ratio: float = 0.9) -> bool:
    """判断缓存是否缺少有效元数据（行业占位、无 ST、或复权因子未写入）。"""
    if df.empty or "industry" not in df.columns:
        return True
    unknown_share = (df["industry"].fillna("UNKNOWN") == "UNKNOWN").mean()
    has_st = bool(df.get("is_st", pd.Series(dtype=bool)).any())
    adj = df["adj_factor"].fillna(1.0) if "adj_factor" in df.columns else pd.Series([1.0])
    adj_flat = bool((adj == 1.0).all())
    if unknown_share >= unknown_ratio and not has_st:
        return True
    return adj_flat and len(df) > 500


def infer_suspended_rows(df: pd.DataFrame) -> pd.Series:
    """按行推断停牌：无量、无价或 OHLC 全为 0。"""
    vol = df["volume"].fillna(0) if "volume" in df.columns else pd.Series(0, index=df.index)
    close = df["close"] if "close" in df.columns else pd.Series(pd.NA, index=df.index)
    cond = vol <= 0
    cond |= close.isna()
    for col in ("open", "high", "low", "close"):
        if col in df.columns:
            cond |= df[col].fillna(0) <= 0
    return cond.fillna(False).astype(bool)


def enrich_with_akshare_metadata(
    df: pd.DataFrame,
    codes: list[str],
    *,
    max_industry_boards: Optional[int] = None,
) -> pd.DataFrame:
    """仅用 AkShare 补 ST/行业/停牌（Tushare 不可用或字段缺失时的备用）。"""
    norm = [normalize_stock_code(c) for c in codes]
    st_map, industry_map = build_metadata_maps(
        norm,
        tushare_token=None,
        max_industry_boards=max_industry_boards,
        prefer_tushare=False,
        akshare_fallback=True,
    )
    return apply_metadata_to_prices(df, st_map, industry_map)


def merge_akshare_metadata_gaps(
    df: pd.DataFrame,
    codes: list[str],
    *,
    max_industry_boards: Optional[int] = None,
) -> pd.DataFrame:
    """在已有 Tushare 结果上，用 AkShare 填补 UNKNOWN 行业与缺失 ST。"""
    norm = [normalize_stock_code(c) for c in codes]
    st_map, industry_map = build_metadata_maps(
        norm,
        tushare_token=None,
        max_industry_boards=max_industry_boards,
        prefer_tushare=False,
        akshare_fallback=True,
    )
    out = df.copy()
    out["code"] = out["code"].map(lambda c: normalize_stock_code(str(c)))
    if "industry" in out.columns:
        unknown_mask = out["industry"].fillna("UNKNOWN").eq("UNKNOWN")
        out.loc[unknown_mask, "industry"] = out.loc[unknown_mask, "code"].map(
            lambda c: industry_map.get(c, "UNKNOWN")
        )
    else:
        out["industry"] = out["code"].map(lambda c: industry_map.get(c, "UNKNOWN"))
    if "is_st" in out.columns:
        ak_st = out["code"].map(lambda c: bool(st_map.get(c, False)))
        out["is_st"] = out["is_st"].fillna(False).astype(bool) | ak_st
    else:
        out["is_st"] = out["code"].map(lambda c: bool(st_map.get(c, False)))
    out["is_suspended"] = infer_suspended_rows(out)
    return out


def apply_metadata_to_prices(
    df: pd.DataFrame,
    st_map: dict[str, bool],
    industry_map: dict[str, str],
) -> pd.DataFrame:
    """将 code 级 ST/行业写入行情表，并刷新停牌列。"""
    out = df.copy()
    out["code"] = out["code"].map(lambda c: normalize_stock_code(str(c)))
    mapped_st = out["code"].map(lambda c: bool(st_map.get(c, False)))
    if "is_st" in out.columns:
        out["is_st"] = out["is_st"].fillna(False).astype(bool) | mapped_st
    else:
        out["is_st"] = mapped_st
    out["industry"] = out["code"].map(lambda c: industry_map.get(c, "UNKNOWN"))
    inferred_suspended = infer_suspended_rows(out)
    if "is_suspended" in out.columns:
        out["is_suspended"] = (
            out["is_suspended"].fillna(False).astype(bool)
            | inferred_suspended
        )
    else:
        out["is_suspended"] = inferred_suspended
    return out


def build_metadata_maps(
    codes: list[str],
    *,
    tushare_token: Optional[str] = None,
    max_industry_boards: Optional[int] = None,
    prefer_tushare: bool = False,
    akshare_fallback: bool = True,
) -> tuple[dict[str, bool], dict[str, str]]:
    """批量获取 ST 与行业（多源、带日志，失败保留默认值）。"""
    norm_codes = [normalize_stock_code(c) for c in codes]
    st_map: dict[str, bool] = {c: False for c in norm_codes}
    industry_map: dict[str, str] = {c: "UNKNOWN" for c in norm_codes}

    if prefer_tushare:
        from .tushare_metadata import TushareMetadataClient

        client = TushareMetadataClient(token=tushare_token)
        if client.available:
            industry_map = client.industry_map(norm_codes)
        if akshare_fallback:
            _fill_st_from_names(st_map)
            _fill_st_from_akshare_list(st_map)
            if any(v == "UNKNOWN" for v in industry_map.values()):
                _fill_industry_from_akshare_boards(
                    industry_map, max_boards=max_industry_boards
                )
    else:
        _fill_st_from_names(st_map)
        _fill_st_from_akshare_list(st_map)
        _fill_industry_from_tushare(industry_map, tushare_token)
        _fill_industry_from_akshare_boards(industry_map, max_boards=max_industry_boards)

    n_st = sum(st_map.values())
    n_ind = sum(1 for v in industry_map.values() if v != "UNKNOWN")
    logger.info(
        "元数据: %d 只股票, ST=%d, 已匹配行业=%d",
        len(norm_codes),
        n_st,
        n_ind,
    )
    return st_map, industry_map


def _fill_st_from_names(st_map: dict[str, bool]) -> None:
    try:
        import akshare as ak

        info = ak.stock_info_a_code_name()
        code_col = "code" if "code" in info.columns else info.columns[0]
        name_col = "name" if "name" in info.columns else info.columns[1]
        for _, row in info.iterrows():
            c = normalize_stock_code(str(row[code_col]))
            if c not in st_map:
                continue
            name = str(row[name_col])
            if _is_st_name(name):
                st_map[c] = True
    except Exception as e:
        logger.warning("ST 名称表 enrichment 失败: %s", e)


def _fill_st_from_akshare_list(st_map: dict[str, bool]) -> None:
    try:
        import akshare as ak

        st_df = ak.stock_zh_a_st_em()
        code_col = None
        for col in ("代码", "code", "symbol"):
            if col in st_df.columns:
                code_col = col
                break
        if code_col is None:
            code_col = st_df.columns[0]
        for raw in st_df[code_col].tolist():
            c = normalize_stock_code(str(raw))
            if c in st_map:
                st_map[c] = True
    except Exception as e:
        logger.warning("ST 列表 enrichment 失败: %s", e)


def _fill_industry_from_tushare(
    industry_map: dict[str, str],
    token: Optional[str],
) -> None:
    from .fetchers.tushare_source import resolve_tushare_token

    tok = resolve_tushare_token(token)
    if not tok:
        return
    try:
        import tushare as ts

        ts.set_token(tok)
        api = ts.pro_api()
        basic = api.stock_basic(
            exchange="",
            list_status="L",
            fields="symbol,industry",
        )
        for _, row in basic.iterrows():
            c = normalize_stock_code(str(row["symbol"]))
            if c in industry_map and pd.notna(row.get("industry")):
                ind = str(row["industry"]).strip()
                if ind:
                    industry_map[c] = ind
        logger.info("Tushare stock_basic 行业填充完成")
    except Exception as e:
        logger.warning("Tushare 行业 enrichment 失败: %s", e)


def _fill_industry_from_akshare_boards(
    industry_map: dict[str, str],
    *,
    max_boards: Optional[int] = None,
) -> None:
    missing = [c for c, v in industry_map.items() if v == "UNKNOWN"]
    if not missing:
        return
    try:
        import akshare as ak

        boards = ak.stock_board_industry_name_em()
        name_col = "板块名称" if "板块名称" in boards.columns else boards.columns[1]
        board_names = boards[name_col].tolist()
        if max_boards is not None:
            board_names = board_names[: int(max_boards)]

        for industry in board_names:
            if not any(v == "UNKNOWN" for v in industry_map.values()):
                break
            try:
                cons = ak.stock_board_industry_cons_em(symbol=str(industry))
                code_col = "代码" if "代码" in cons.columns else cons.columns[1]
                for _, row in cons.iterrows():
                    c = normalize_stock_code(str(row[code_col]))
                    if c in industry_map and industry_map[c] == "UNKNOWN":
                        industry_map[c] = str(industry)
            except Exception:
                continue
    except Exception as e:
        logger.warning("AkShare 行业板块 enrichment 失败: %s", e)


def _is_st_name(name: str) -> bool:
    n = (name or "").strip()
    if not n:
        return False
    if n.upper().startswith("ST") or n.startswith("*"):
        return True
    return bool(_ST_NAME_RE.search(n))
