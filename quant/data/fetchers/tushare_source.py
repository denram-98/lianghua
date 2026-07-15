"""Tushare Pro 日线（需 Token，有配额限制）。"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

import pandas as pd

from ..codes import normalize_stock_code, to_tushare_code
from .base import DailySource, DataFetchError

logger = logging.getLogger(__name__)


def resolve_tushare_token(explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        return explicit.strip() or None
    return (os.environ.get("TUSHARE_TOKEN") or os.environ.get("TUSHARE_PRO_TOKEN") or "").strip() or None


class TushareSource(DailySource):
    name = "tushare"

    def __init__(
        self,
        token: Optional[str] = None,
        *,
        rate_limit_per_minute: int = 80,
        use_qfq: bool = True,
    ):
        self.token = resolve_tushare_token(token)
        self.rate_limit_per_minute = rate_limit_per_minute
        self.use_qfq = use_qfq
        self._api = None
        self._call_count = 0
        self._minute_start: Optional[float] = None
        if self.token:
            self._init_api()
        else:
            logger.warning("未配置 TUSHARE_TOKEN，Tushare 数据源不可用")

    @property
    def available(self) -> bool:
        return self._api is not None

    def _init_api(self) -> None:
        try:
            import tushare as ts

            ts.set_token(self.token)
            self._api = ts.pro_api()
            logger.info("Tushare API 已初始化")
        except Exception as e:
            logger.error("Tushare 初始化失败: %s", e)
            self._api = None

    def _check_rate_limit(self) -> None:
        now = time.time()
        if self._minute_start is None or now - self._minute_start >= 60:
            self._minute_start = now
            self._call_count = 0
        if self._call_count >= self.rate_limit_per_minute:
            wait = max(0.0, 60 - (now - self._minute_start)) + 1.0
            logger.warning("Tushare 触达速率上限，等待 %.1fs", wait)
            time.sleep(wait)
            self._minute_start = time.time()
            self._call_count = 0
        self._call_count += 1

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        if self._api is None:
            raise DataFetchError("Tushare 未配置 Token（环境变量 TUSHARE_TOKEN）")

        import tushare as ts

        self._check_rate_limit()
        ts_code = to_tushare_code(code)
        start_s = start.replace("-", "")
        end_s = end.replace("-", "")
        c = normalize_stock_code(code)

        try:
            if self.use_qfq:
                df = ts.pro_bar(
                    ts_code=ts_code,
                    start_date=start_s,
                    end_date=end_s,
                    adj="qfq",
                    api=self._api,
                )
            else:
                df = self._api.daily(
                    ts_code=ts_code,
                    start_date=start_s,
                    end_date=end_s,
                )
        except Exception as e:
            raise DataFetchError(str(e)) from e

        if df is None or df.empty:
            raise DataFetchError("Tushare 返回空")

        return self._normalize(df, c)

    @staticmethod
    def _normalize(df: pd.DataFrame, code: str) -> pd.DataFrame:
        out = df.copy()
        if "trade_date" in out.columns:
            out = out.rename(columns={"trade_date": "date"})
        if "vol" in out.columns and "volume" not in out.columns:
            out = out.rename(columns={"vol": "volume"})
        out["date"] = pd.to_datetime(out["date"])
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in out.columns:
                out[col] = pd.to_numeric(out[col], errors="coerce")
        if "volume" in out.columns:
            # Tushare daily/pro_bar 成交量单位为手
            out["volume"] = (out["volume"] * 100).astype("int64")
        if "amount" in out.columns:
            # 成交额：千元 -> 元
            out["amount"] = out["amount"] * 1000
        out["code"] = code
        if "amount" not in out.columns and "volume" in out.columns and "close" in out.columns:
            out["amount"] = out["volume"] * out["close"]
        return out[["date", "code", "open", "high", "low", "close", "volume", "amount"]].dropna(
            subset=["date", "close"]
        )
