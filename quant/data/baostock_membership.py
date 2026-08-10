"""BaoStock 指定日期指数成分查询；为 PIT panel 提供来源适配器。"""
from __future__ import annotations

import time

import pandas as pd

from .codes import normalize_stock_code
from .fetchers.baostock_source import (
    _ensure_login,
    _is_retryable_error,
    _reset_login,
)
from .fetchers.base import DataFetchError

_QUERY_NAMES = {
    "csi500": "query_zz500_stocks",
    "zz500": "query_zz500_stocks",
    "csi300": "query_hs300_stocks",
    "hs300": "query_hs300_stocks",
    "sz50": "query_sz50_stocks",
}


def baostock_membership_endpoint(universe: str) -> str:
    key = str(universe).strip().lower()
    try:
        return f"baostock.{_QUERY_NAMES[key]}(date)"
    except KeyError:
        raise ValueError(f"BaoStock 不支持历史成分股票池: {universe}") from None


def query_baostock_membership(
    session: str,
    *,
    universe: str,
    max_retries: int = 4,
) -> list[str]:
    """查询一个明确交易日的指数成分，不做相邻日期推断。"""
    import baostock as bs

    date = pd.Timestamp(session).strftime("%Y-%m-%d")
    key = str(universe).strip().lower()
    try:
        query = getattr(bs, _QUERY_NAMES[key])
    except KeyError:
        raise ValueError(f"BaoStock 不支持历史成分股票池: {universe}") from None
    last_error = ""
    for attempt in range(max(1, int(max_retries))):
        _ensure_login()
        result = query(date)
        if result.error_code != "0":
            last_error = result.error_msg or result.error_code
            if _is_retryable_error(last_error) and attempt + 1 < max_retries:
                _reset_login()
                time.sleep(1.5 * (attempt + 1))
                continue
            raise DataFetchError(
                f"BaoStock 历史成分查询失败 {date}: {last_error}"
            )
        rows: list[list[str]] = []
        while result.error_code == "0" and result.next():
            rows.append(result.get_row_data())
        response_date = str(getattr(result, "date", "") or "").strip()
        if response_date and pd.Timestamp(response_date).strftime(
            "%Y-%m-%d"
        ) != date:
            raise DataFetchError(
                f"BaoStock 历史成分响应日期不匹配: "
                f"requested={date}, response={response_date}"
            )
        frame = pd.DataFrame(rows, columns=result.fields)
        if "code" not in frame.columns or frame.empty:
            raise DataFetchError(f"BaoStock 历史成分返回空: {date}")
        return sorted(
            {
                normalize_stock_code(str(value))
                for value in frame["code"]
                if str(value).strip()
            }
        )
    raise DataFetchError(
        f"BaoStock 历史成分查询失败 {date}: {last_error}"
    )


def close_baostock_membership_session() -> None:
    _reset_login()


__all__ = [
    "baostock_membership_endpoint",
    "close_baostock_membership_session",
    "query_baostock_membership",
]
