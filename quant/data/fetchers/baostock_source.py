"""BaoStock 历史 K 线（日线 / 5·15·30·60 分钟，免费稳定）。"""
from __future__ import annotations

import re
import threading
import time

import pandas as pd

from ..codes import normalize_stock_code, to_baostock_code
from .base import DailySource, DataFetchError

_LOGIN_LOCK = threading.Lock()
_LOGGED_IN = False

_DAILY_FIELDS = (
    "date,code,open,high,low,close,preclose,volume,amount,"
    "adjustflag,turn,tradestatus,pctChg,isST"
)
_MINUTE_FIELDS = "date,time,code,open,high,low,close,volume,amount,adjustflag"
_MINUTE_FREQUENCIES = frozenset({"5", "15", "30", "60"})
_MAX_QUERY_RETRIES = 4


def _ensure_login() -> None:
    global _LOGGED_IN
    with _LOGIN_LOCK:
        if _LOGGED_IN:
            return
        import baostock as bs

        result = bs.login()
        if result.error_code != "0":
            raise DataFetchError(f"BaoStock login 失败: {result.error_msg}")
        _LOGGED_IN = True


def _reset_login() -> None:
    global _LOGGED_IN
    with _LOGIN_LOCK:
        if not _LOGGED_IN:
            return
        try:
            import baostock as bs

            bs.logout()
        except Exception:
            pass
        _LOGGED_IN = False


def _is_retryable_error(message: str) -> bool:
    msg = (message or "").lower()
    keys = (
        "网络",
        "network",
        "connection",
        "10054",
        "reset",
        "timeout",
        "接收数据异常",
        "remote",
        "未登录",
        "登录",
        "login",
    )
    return any(k in msg for k in keys)


def _parse_one_bar_time(day: pd.Timestamp, raw_time: str) -> pd.Timestamp:
    """解析 BaoStock 分钟线 time 列（支持 09:35:00 / 093500000 / 20200102093500000）。"""
    t = str(raw_time).strip()
    if not t or t.lower() in ("nan", "none"):
        return pd.NaT

    if ":" in t:
        part = t.split(".")[0].strip()
        if part.count(":") >= 2 and len(part) <= 10:
            return pd.Timestamp(f"{day.strftime('%Y-%m-%d')} {part}")
        parsed = pd.to_datetime(part, errors="coerce")
        return parsed if not pd.isna(parsed) else pd.NaT

    digits = re.sub(r"\D", "", t)
    if len(digits) >= 14:
        d = digits[:8]
        hh, mm, ss = digits[8:10], digits[10:12], digits[12:14]
        return pd.Timestamp(f"{d[:4]}-{d[4:6]}-{d[6:8]} {hh}:{mm}:{ss}")
    if len(digits) >= 6:
        hh, mm, ss = digits[:2], digits[2:4], digits[4:6]
        return pd.Timestamp(f"{day.strftime('%Y-%m-%d')} {hh}:{mm}:{ss}")
    return pd.NaT


def _parse_bar_datetime(date_series: pd.Series, time_series: pd.Series) -> pd.Series:
    dates = pd.to_datetime(date_series, errors="coerce")
    return pd.Series(
        [_parse_one_bar_time(d, t) for d, t in zip(dates, time_series)],
        index=date_series.index,
    )


class BaostockSource(DailySource):
    name = "baostock"

    def __init__(self, frequency: str = "d") -> None:
        freq = str(frequency).lower()
        if freq in ("day", "daily"):
            freq = "d"
        if freq not in _MINUTE_FREQUENCIES and freq != "d":
            raise ValueError(f"不支持的 BaoStock frequency: {frequency}")
        self.frequency = freq

    @property
    def is_intraday(self) -> bool:
        return self.frequency in _MINUTE_FREQUENCIES

    def _query_rows(self, bs_code: str, fields: str, start_s: str, end_s: str) -> pd.DataFrame:
        import baostock as bs

        last_err = ""
        for attempt in range(_MAX_QUERY_RETRIES):
            _ensure_login()
            rows: list[list[str]] = []
            result_fields: list[str] = []
            query_error = ""
            with _LOGIN_LOCK:
                try:
                    rs = bs.query_history_k_data_plus(
                        bs_code,
                        fields,
                        start_date=start_s,
                        end_date=end_s,
                        frequency=self.frequency,
                        adjustflag="2",
                    )
                    if rs.error_code != "0":
                        query_error = rs.error_msg or rs.error_code
                    else:
                        result_fields = list(rs.fields)
                        while rs.next():
                            rows.append(rs.get_row_data())
                        if rs.error_code != "0":
                            query_error = rs.error_msg or rs.error_code
                except Exception as exc:
                    query_error = str(exc) or type(exc).__name__

            if query_error:
                last_err = query_error
                if (
                    _is_retryable_error(last_err)
                    and attempt < _MAX_QUERY_RETRIES - 1
                ):
                    _reset_login()
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise DataFetchError(f"BaoStock query 失败: {last_err}")

            if rows:
                return pd.DataFrame(rows, columns=result_fields)

            last_err = "BaoStock 返回空"
            if attempt < _MAX_QUERY_RETRIES - 1:
                _reset_login()
                time.sleep(1.5 * (attempt + 1))
                continue
            raise DataFetchError(last_err)

        raise DataFetchError(last_err or "BaoStock query 失败")

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        c = normalize_stock_code(code)
        bs_code = to_baostock_code(c)
        start_s = pd.Timestamp(start).strftime("%Y-%m-%d")
        end_s = pd.Timestamp(end).strftime("%Y-%m-%d")
        fields = _MINUTE_FIELDS if self.is_intraday else _DAILY_FIELDS
        raw = self._query_rows(bs_code, fields, start_s, end_s)
        return self._normalize(raw, c)

    def _normalize(self, df: pd.DataFrame, code: str) -> pd.DataFrame:
        out = df.copy()
        if self.is_intraday and "time" in out.columns:
            out["date"] = _parse_bar_datetime(out["date"], out["time"])
        else:
            out["date"] = pd.to_datetime(out["date"], errors="coerce")
        if not self.is_intraday:
            suspended = (
                out.get("tradestatus", pd.Series("1", index=out.index))
                .fillna("")
                .astype(str)
                .str.strip()
                .eq("0")
            )
            is_st = (
                out.get("isST", pd.Series("0", index=out.index))
                .fillna("0")
                .astype(str)
                .str.strip()
                .eq("1")
            )
        else:
            suspended = pd.Series(False, index=out.index)
            is_st = pd.Series(False, index=out.index)
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in out.columns:
                out[col] = pd.to_numeric(out[col], errors="coerce")
        if not self.is_intraday:
            preclose = pd.to_numeric(
                out.get("preclose", pd.Series(pd.NA, index=out.index)),
                errors="coerce",
            )
            valid_reference = preclose.where(preclose > 0)
            for col in ("open", "high", "low", "close"):
                if col in out.columns:
                    invalid = suspended & (
                        out[col].isna() | out[col].le(0)
                    )
                    out.loc[invalid, col] = valid_reference.loc[invalid]
            for col in ("volume", "amount"):
                if col in out.columns:
                    out.loc[suspended & out[col].isna(), col] = 0.0
            out["is_suspended"] = suspended.astype(bool)
            out["is_st"] = is_st.astype(bool)
        if "amount" not in out.columns and {"volume", "close"}.issubset(out.columns):
            out["amount"] = out["volume"] * out["close"]
        out["code"] = normalize_stock_code(code)
        out = out.dropna(subset=["date", "close"])
        out = out[out["close"] > 0]
        cols = [
            "date", "code", "open", "high", "low", "close", "volume",
            "amount", "is_suspended", "is_st",
        ]
        return out[[c for c in cols if c in out.columns]].reset_index(drop=True)


def baostock_logout() -> None:
    """进程结束前登出，避免未关闭 socket 警告。"""
    _reset_login()
