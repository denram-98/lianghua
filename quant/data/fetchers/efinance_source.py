"""efinance 日线备选数据源。"""
from __future__ import annotations

import pandas as pd

from ..codes import normalize_stock_code
from .base import DailySource, DataFetchError


class EfinanceSource(DailySource):
    name = "efinance"

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        try:
            import efinance as ef
        except ImportError as e:
            raise DataFetchError("未安装 efinance") from e

        c = normalize_stock_code(code)
        beg = start.replace("-", "")
        end_s = end.replace("-", "")
        df = ef.stock.get_quote_history(c, beg=beg, end=end_s, klt=101, fqt=1)
        if df is None or df.empty:
            raise DataFetchError("efinance 返回空")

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
        out["date"] = pd.to_datetime(out["date"])
        out["code"] = c
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in out.columns:
                out[col] = pd.to_numeric(out[col], errors="coerce")
        if "amount" not in out.columns:
            out["amount"] = out["volume"] * out["close"]
        return out[["date", "code", "open", "high", "low", "close", "volume", "amount"]]
