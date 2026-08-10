"""多源日线拉取：支持熔断、补字段降级与短时缓存。"""
from __future__ import annotations

import logging
import random
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Sequence

import pandas as pd

from quant.data.calendar import trading_days_between
from quant.data.proxy_policy import domestic_network_session

logger = logging.getLogger(__name__)

REQUIRED_DAILY_COLUMNS = ["date", "code", "open", "high", "low", "close", "volume", "amount"]
SOURCE_STATUS_COLUMNS = ["is_suspended", "is_st"]
SUPPLEMENT_COLUMNS = ["open", "high", "low", "close", "volume", "amount"]


class DataFetchError(Exception):
    pass


class DailySource(ABC):
    name: str = "base"

    @abstractmethod
    def fetch_daily(
        self,
        code: str,
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """返回列至少含 date, open, high, low, close, volume, amount。"""


@dataclass
class _BreakerState:
    fail_count: int = 0
    opened_until_ts: float = 0.0


class CircuitBreaker:
    def __init__(self, *, fail_threshold: int = 3, cooldown_seconds: float = 120.0):
        self.fail_threshold = max(1, int(fail_threshold))
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self._state: dict[str, _BreakerState] = {}

    def is_available(self, source_name: str) -> bool:
        st = self._state.get(source_name)
        if st is None:
            return True
        return time.time() >= st.opened_until_ts

    def record_success(self, source_name: str) -> None:
        st = self._state.setdefault(source_name, _BreakerState())
        st.fail_count = 0
        st.opened_until_ts = 0.0

    def record_failure(self, source_name: str) -> None:
        st = self._state.setdefault(source_name, _BreakerState())
        st.fail_count += 1
        if st.fail_count >= self.fail_threshold:
            st.fail_count = 0
            st.opened_until_ts = time.time() + self.cooldown_seconds


class MultiSourceFetcher:
    def __init__(
        self,
        sources: Sequence[DailySource],
        *,
        sleep_range: tuple[float, float] = (0.4, 1.2),
        enable_circuit_breaker: bool = True,
        circuit_fail_threshold: int = 3,
        circuit_cooldown_seconds: float = 120.0,
        supplement_missing_fields: bool = True,
        supplement_missing_dates: bool = True,
        supplement_max_sources: int = 1,
        in_memory_cache_ttl_seconds: float = 300.0,
        bypass_proxy: bool = True,
    ):
        if not sources:
            raise ValueError("至少需要一个数据源")
        self.sources = list(sources)
        self.sleep_range = sleep_range
        self.supplement_missing_fields = bool(supplement_missing_fields)
        self.supplement_missing_dates = bool(supplement_missing_dates)
        self.supplement_max_sources = max(0, int(supplement_max_sources))
        self.in_memory_cache_ttl_seconds = max(0.0, float(in_memory_cache_ttl_seconds))
        self.bypass_proxy = bool(bypass_proxy)
        self._cache: dict[tuple[str, str, str], tuple[float, pd.DataFrame]] = {}
        self._breaker = (
            CircuitBreaker(
                fail_threshold=circuit_fail_threshold,
                cooldown_seconds=circuit_cooldown_seconds,
            )
            if enable_circuit_breaker
            else None
        )

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        cache_key = (code, start, end)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        primary: Optional[pd.DataFrame] = None
        primary_source: str = ""
        last_err: Optional[Exception] = None
        errors: list[str] = []
        supplement_attempts = 0

        for src in self.sources:
            if self._breaker and not self._breaker.is_available(src.name):
                logger.warning("[%s] 熔断中，跳过 %s", src.name, code)
                continue
            try:
                self._throttle()
                with domestic_network_session(enabled=self.bypass_proxy):
                    df = src.fetch_daily(code, start, end)
                normalized = self._normalize_result(df, code)
                if normalized.empty:
                    raise DataFetchError("empty")
                normalized["price_source"] = src.name
                normalized["status_source"] = (
                    src.name
                    if set(SOURCE_STATUS_COLUMNS).issubset(normalized.columns)
                    else ""
                )
                normalized["fallback_sources"] = ""

                if self._breaker:
                    self._breaker.record_success(src.name)

                if primary is None:
                    primary = normalized
                    primary_source = src.name
                    logger.info("[%s] %s 成功 %d 行", src.name, code, len(primary))
                    if not self._needs_supplement(primary, start=start, end=end):
                        self._cache_set(cache_key, primary)
                        return primary
                    continue

                if (
                    supplement_attempts < self.supplement_max_sources
                    and self._needs_supplement(primary, start=start, end=end)
                ):
                    supplement_attempts += 1
                    primary, merged_fields = self._supplement(primary, normalized)
                    if merged_fields:
                        logger.info(
                            "[%s] %s 补齐字段: %s（主源=%s）",
                            src.name,
                            code,
                            ",".join(merged_fields),
                            primary_source,
                        )
                    if not self._needs_supplement(primary, start=start, end=end):
                        break
            except Exception as e:
                last_err = e
                err_type = self._classify_error(e)
                errors.append(f"[{src.name}/{err_type}] {e}")
                if self._breaker:
                    self._breaker.record_failure(src.name)
                logger.warning("[%s] %s 失败(%s): %s", src.name, code, err_type, e)

        if primary is not None:
            self._cache_set(cache_key, primary)
            return primary
        raise DataFetchError(f"{code} 所有数据源失败: {'; '.join(errors) or last_err}")

    def _cache_get(self, key: tuple[str, str, str]) -> Optional[pd.DataFrame]:
        if self.in_memory_cache_ttl_seconds <= 0:
            return None
        row = self._cache.get(key)
        if not row:
            return None
        ts, df = row
        if time.time() - ts > self.in_memory_cache_ttl_seconds:
            self._cache.pop(key, None)
            return None
        return df.copy()

    def _cache_set(self, key: tuple[str, str, str], df: pd.DataFrame) -> None:
        if self.in_memory_cache_ttl_seconds <= 0:
            return
        self._cache[key] = (time.time(), df.copy())

    @staticmethod
    def _classify_error(exc: Exception) -> str:
        msg = str(exc).lower()
        if any(k in msg for k in ("rate", "limit", "quota", "429", "频率", "限流")):
            return "rate_limit"
        if any(k in msg for k in ("timeout", "timed out", "connection", "network")):
            return "network"
        if any(k in msg for k in ("empty", "no data", "返回空")):
            return "empty"
        return "unknown"

    @staticmethod
    def _normalize_result(df: pd.DataFrame, code: str) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame(columns=REQUIRED_DAILY_COLUMNS)
        out = df.copy()
        if "date" in out.columns:
            out["date"] = pd.to_datetime(out["date"], errors="coerce")
        if "code" not in out.columns:
            out["code"] = code
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in out.columns:
                out[col] = pd.to_numeric(out[col], errors="coerce")
        if "amount" not in out.columns and {"volume", "close"}.issubset(out.columns):
            out["amount"] = out["volume"] * out["close"]
        existing = [
            c
            for c in [*REQUIRED_DAILY_COLUMNS, *SOURCE_STATUS_COLUMNS]
            if c in out.columns
        ]
        out = out[existing]
        return out.dropna(subset=[c for c in ("date", "code", "close") if c in out.columns]).reset_index(drop=True)

    def _needs_supplement(
        self,
        df: pd.DataFrame,
        *,
        start: str,
        end: str,
    ) -> bool:
        if self.supplement_missing_fields:
            missing_cols = [c for c in SUPPLEMENT_COLUMNS if c not in df.columns]
            if missing_cols or df[SUPPLEMENT_COLUMNS].isna().any().any():
                return True
        if self.supplement_missing_dates:
            expected = {
                pd.Timestamp(day).normalize()
                for day in trading_days_between(start, end)
            }
            observed = set(pd.to_datetime(df["date"]).dt.normalize())
            if expected - observed:
                return True
        return False

    @staticmethod
    def _supplement(primary: pd.DataFrame, fallback: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
        merged_fields: list[str] = []
        merged = primary.merge(
            fallback,
            on=["date", "code"],
            how="outer",
            suffixes=("", "_fb"),
            indicator=True,
        )
        supplemented_rows = merged["_merge"].eq("right_only")
        for col in SUPPLEMENT_COLUMNS:
            fb_col = f"{col}_fb"
            if col not in merged.columns and fb_col in merged.columns:
                merged[col] = merged[fb_col]
                merged_fields.append(col)
                continue
            if col in merged.columns and fb_col in merged.columns:
                missing = merged[col].isna() & merged[fb_col].notna()
                before = int(merged[col].isna().sum())
                merged[col] = merged[col].where(~merged[col].isna(), merged[fb_col])
                supplemented_rows |= missing
                after = int(merged[col].isna().sum())
                if after < before:
                    merged_fields.append(col)
        for col in SOURCE_STATUS_COLUMNS:
            fb_col = f"{col}_fb"
            if col not in merged.columns and fb_col in merged.columns:
                merged[col] = merged[fb_col]
            elif col in merged.columns and fb_col in merged.columns:
                merged[col] = merged[col].where(
                    merged[col].notna(),
                    merged[fb_col],
                )
        if "price_source_fb" in merged.columns:
            merged["price_source"] = merged["price_source"].fillna(
                merged["price_source_fb"]
            )
            fallback_name = merged["price_source_fb"].fillna("").astype(str)
            existing = merged["fallback_sources"].fillna("").astype(str)
            add_fallback = supplemented_rows & fallback_name.ne("")
            merged.loc[add_fallback, "fallback_sources"] = [
                ",".join(dict.fromkeys(filter(None, (old, new))))
                for old, new in zip(
                    existing[add_fallback], fallback_name[add_fallback]
                )
            ]
        if "status_source_fb" in merged.columns:
            if "status_source" not in merged.columns:
                merged["status_source"] = ""
            status_source = (
                merged["status_source"].fillna("").astype(str).str.strip()
            )
            fallback_status_source = (
                merged["status_source_fb"].fillna("").astype(str).str.strip()
            )
            use_fallback_status = (
                status_source.eq("") & fallback_status_source.ne("")
            )
            merged.loc[use_fallback_status, "status_source"] = (
                fallback_status_source[use_fallback_status]
            )
        keep = [
            c
            for c in merged.columns
            if not c.endswith("_fb") and c != "_merge"
        ]
        return (
            merged[keep].sort_values(["code", "date"]).reset_index(drop=True),
            sorted(set(merged_fields)),
        )

    def _throttle(self) -> None:
        time.sleep(random.uniform(*self.sleep_range))
