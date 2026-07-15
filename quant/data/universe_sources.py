"""股票池代码列表（指数成分等）。"""
from __future__ import annotations

from typing import Iterable, List

from .codes import normalize_stock_code, is_a_share_code


def resolve_universe(
    source: str,
    *,
    custom_codes: Iterable[str] | None = None,
    max_stocks: int | None = None,
) -> List[str]:
    """解析股票池。

    source:
        - csi300 / hs300: 沪深300
        - csi500 / zz500: 中证500
        - custom: 使用 custom_codes
    """
    source = (source or "csi300").lower()
    if source == "custom":
        if not custom_codes:
            raise ValueError("universe=custom 时必须提供 codes")
        codes = [normalize_stock_code(c) for c in custom_codes]
    else:
        codes = _index_constituents(source)

    codes = [c for c in codes if is_a_share_code(c)]
    if max_stocks is not None:
        codes = codes[: int(max_stocks)]
    return sorted(set(codes))


def _index_constituents(source: str) -> List[str]:
    import akshare as ak

    index_map = {
        "csi300": "000300",
        "hs300": "000300",
        "csi500": "000905",
        "zz500": "000905",
    }
    symbol = index_map.get(source)
    if not symbol:
        raise ValueError(f"未知指数池: {source}")

    df = ak.index_stock_cons(symbol=symbol)
    for col in ("品种代码", "成分券代码", "con_code", "code"):
        if col in df.columns:
            return [normalize_stock_code(str(x)) for x in df[col].tolist()]
    # 兜底：第一列
    return [normalize_stock_code(str(x)) for x in df.iloc[:, 0].tolist()]


def build_metadata_maps(
    codes: List[str],
    *,
    tushare_token: str | None = None,
    max_industry_boards: int | None = None,
    prefer_tushare: bool = False,
    akshare_fallback: bool = True,
) -> tuple[dict[str, bool], dict[str, str]]:
    """批量获取 ST 标记与行业（实现见 quant.data.metadata）。"""
    from .metadata import build_metadata_maps as _build

    return _build(
        list(codes),
        tushare_token=tushare_token,
        max_industry_boards=max_industry_boards,
        prefer_tushare=prefer_tushare,
        akshare_fallback=akshare_fallback,
    )
