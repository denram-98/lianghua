"""AkShare 日线（东方财富主接口 + 新浪/腾讯备选）。"""
from __future__ import annotations

import pandas as pd

from ..codes import exchange_prefix, normalize_stock_code
from .base import DailySource, DataFetchError


def _to_tx_symbol(code: str) -> str:
    c = normalize_stock_code(code)
    return f"{exchange_prefix(c)}{c}"


class AkshareSource(DailySource):
    name = "akshare"

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        import akshare as ak

        c = normalize_stock_code(code)
        start_s = start.replace("-", "")
        end_s = end.replace("-", "")
        errors: list[str] = []

        for method in (
            self._em,
            self._sina,
            self._tx,
        ):
            try:
                df = method(ak, c, start_s, end_s)
                if df is not None and not df.empty:
                    return self._normalize(df, c)
            except Exception as e:
                errors.append(str(e))

        raise DataFetchError("; ".join(errors) or "empty")

    @staticmethod
    def _em(ak, code: str, start: str, end: str) -> pd.DataFrame:
        return ak.stock_zh_a_hist(
            symbol=code,
            period="daily",
            start_date=start,
            end_date=end,
            adjust="qfq",
        )

    @staticmethod
    def _sina(ak, code: str, start: str, end: str) -> pd.DataFrame:
        sym = _to_tx_symbol(code)
        if sym.startswith("sh"):
            sina = f"sh{code}"
        elif sym.startswith("sz"):
            sina = f"sz{code}"
        else:
            sina = sym
        return ak.stock_zh_a_daily(symbol=sina, adjust="qfq")

    @staticmethod
    def _tx(ak, code: str, start: str, end: str) -> pd.DataFrame:
        return ak.stock_zh_a_hist_tx(
            symbol=_to_tx_symbol(code),
            start_date=start,
            end_date=end,
            adjust="qfq",
        )

    @staticmethod
    def _normalize(df: pd.DataFrame, code: str) -> pd.DataFrame:
        col_map = {
            "日期": "date",
            "开盘": "open",
            "收盘": "close",
            "最高": "high",
            "最低": "low",
            "成交量": "volume",
            "成交额": "amount",
        }
        out = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})
        if "date" not in out.columns and "date" in df.columns:
            out["date"] = df["date"]
        out["date"] = pd.to_datetime(out["date"])
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in out.columns:
                out[col] = pd.to_numeric(out[col], errors="coerce")
        if "amount" not in out.columns and "volume" in out.columns and "close" in out.columns:
            out["amount"] = out["volume"] * out["close"]
        out["code"] = normalize_stock_code(code)
        return out[["date", "code", "open", "high", "low", "close", "volume", "amount"]].dropna(
            subset=["date", "close"]
        )
