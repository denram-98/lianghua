"""真实行情 Loader：多源拉取 + 本地缓存 + 统一列契约。"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
import tempfile
from typing import Iterable, List, Optional

import pandas as pd

from .loader import REQUIRED_COLUMNS, DataLoader
from .coverage import (
    PRICE_LINEAGE_COLUMNS,
    coverage_manifest_path,
    write_coverage_manifest,
)
from .fetchers import (
    AkshareSource,
    BaostockSource,
    EfinanceSource,
    MultiSourceFetcher,
    TushareSource,
    resolve_tushare_token,
)
from .codes import normalize_stock_code
from .metadata import (
    apply_metadata_to_prices,
    build_metadata_maps,
    metadata_needs_refresh,
)
from .financials import (
    FinancialDataError,
    carry_forward_financials,
    enrich_prices_with_financials,
    financial_refresh_due,
    latest_financial_coverage,
    needs_financial_enrich,
    write_financial_manifest,
)
from .tushare_metadata import enrich_prices_with_tushare, needs_tushare_daily_enrich
from .source_policy import normalize_daily_sources
from .calendar import (
    latest_trading_day,
    next_trading_day_after,
    signal_reference_trading_day,
)
from .proxy_policy import domestic_network_session
from .universe_sources import resolve_universe

logger = logging.getLogger(__name__)


def build_fetcher(
    sources: Optional[List[str]] = None,
    *,
    sleep_range: tuple[float, float] = (0.4, 1.2),
    tushare_token: Optional[str] = None,
    enable_circuit_breaker: bool = True,
    circuit_fail_threshold: int = 3,
    circuit_cooldown_seconds: float = 120.0,
    supplement_missing_fields: bool = True,
    supplement_missing_dates: bool = True,
    supplement_max_sources: int = 1,
    in_memory_cache_ttl_seconds: float = 300.0,
    ensure_akshare_backup: bool = True,
    bypass_proxy: bool = True,
    baostock_frequency: str = "d",
) -> MultiSourceFetcher:
    names = normalize_daily_sources(
        sources,
        tushare_token=tushare_token,
        ensure_akshare_backup=ensure_akshare_backup,
    )
    token = resolve_tushare_token(tushare_token)
    impls: list = []

    for name in names:
        if name == "tushare":
            ts = TushareSource(token=token)
            if ts.available:
                impls.append(ts)
        elif name == "baostock":
            impls.append(BaostockSource(frequency=baostock_frequency))
        elif name == "akshare":
            impls.append(AkshareSource())
        elif name == "efinance":
            impls.append(EfinanceSource())

    if not impls:
        impls = [BaostockSource(frequency=baostock_frequency)]
    freq_label = baostock_frequency if any(s.name == "baostock" for s in impls) else "d"
    logger.info(
        "行情数据源顺序: %s (bar_frequency=%s)",
        " → ".join(s.name for s in impls),
        freq_label,
    )
    return MultiSourceFetcher(
        impls,
        sleep_range=sleep_range,
        enable_circuit_breaker=enable_circuit_breaker,
        circuit_fail_threshold=circuit_fail_threshold,
        circuit_cooldown_seconds=circuit_cooldown_seconds,
        supplement_missing_fields=supplement_missing_fields,
        supplement_missing_dates=supplement_missing_dates,
        supplement_max_sources=supplement_max_sources,
        in_memory_cache_ttl_seconds=in_memory_cache_ttl_seconds,
        bypass_proxy=bypass_proxy,
    )


@dataclass
class RealDataLoader(DataLoader):
    """从网络拉取 A 股日线并转为 quant 标准 long-form。

    设计要点（借鉴 daily_stock_analysis）：
    - 多源自动降级（akshare → efinance）
    - 请求节流，降低封禁风险
    - 支持落盘缓存（parquet），后续走 CSVLoader
    """

    universe: str = "csi300"
    codes: Optional[List[str]] = None
    sources: List[str] = field(default_factory=lambda: ["tushare", "akshare", "efinance"])
    tushare_token: Optional[str] = None
    sleep_range: tuple[float, float] = (0.4, 1.2)
    enable_circuit_breaker: bool = True
    circuit_fail_threshold: int = 3
    circuit_cooldown_seconds: float = 120.0
    supplement_missing_fields: bool = True
    supplement_missing_dates: bool = True
    supplement_max_sources: int = 1
    in_memory_cache_ttl_seconds: float = 300.0
    max_stocks: Optional[int] = None
    cache_path: Optional[str | Path] = None
    use_cache_if_exists: bool = True
    incremental_update: bool = True
    incremental_through_signal_day: bool = True
    enrich_industry: bool = True
    rehydrate_cache_metadata: bool = True
    persist_metadata_to_cache: bool = True
    max_industry_boards: Optional[int] = None
    use_tushare_metadata: bool = True
    tushare_use_st_periods: bool = True
    tushare_use_suspend: bool = True
    tushare_use_adj_factor: bool = True
    tushare_akshare_fallback: bool = True
    ensure_akshare_backup: bool = True
    bypass_proxy_for_domestic: bool = True
    bar_frequency: str = "d"
    enrich_financials: bool = False
    financial_announcement_lag_days: int = 1
    financial_providers: tuple[str, ...] = ("tushare", "akshare")
    financial_min_latest_coverage: float = 0.80
    financial_min_metrics_per_stock: int = 3
    financial_refresh_days: int = 7
    financial_strict: bool = True
    financial_panel_path: str | Path | None = None
    financial_bypass_proxy: bool = False
    checkpoint_per_symbol: bool = False
    checkpoint_interval_symbols: int = 1
    coverage_manifest_enabled: bool = False
    coverage_manifest_file: str | Path | None = None

    def _should_checkpoint(self, cache: Path | None) -> bool:
        return bool(self.checkpoint_per_symbol and cache is not None)

    def _checkpoint_due(self, *, index: int, total: int) -> bool:
        interval = max(1, int(self.checkpoint_interval_symbols))
        return index % interval == 0 or index == total

    def _persist_checkpoint(
        self,
        cache: Path,
        frame: pd.DataFrame,
        *,
        code: str,
        index: int,
        total: int,
    ) -> None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        fd, raw = tempfile.mkstemp(
            prefix=f".{cache.name}.",
            suffix=".tmp",
            dir=cache.parent,
        )
        os.close(fd)
        temporary = Path(raw)
        try:
            frame.to_parquet(temporary, index=False)
            os.replace(temporary, cache)
        finally:
            temporary.unlink(missing_ok=True)
        logger.info(
            "checkpoint [%d/%d] %s 已写入 %s (%d 行, %d 只)",
            index,
            total,
            code,
            cache,
            len(frame),
            frame["code"].nunique(),
        )

    def _quote_range_bounds(
        self, start_s: str, end_s: str
    ) -> tuple[pd.Timestamp, pd.Timestamp]:
        start_ts = pd.Timestamp(start_s).normalize()
        end_ts = pd.Timestamp(end_s).normalize()
        if str(self.bar_frequency).lower() not in ("d", "day", "daily"):
            end_ts = end_ts + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        return start_ts, end_ts

    def load_prices(
        self,
        start: str | pd.Timestamp,
        end: str | pd.Timestamp | None = None,
        universe: Optional[Iterable[str]] = None,
    ) -> pd.DataFrame:
        start_s = pd.Timestamp(start).strftime("%Y-%m-%d")
        end_s = pd.Timestamp(end or pd.Timestamp.today()).strftime("%Y-%m-%d")

        cache = Path(self.cache_path) if self.cache_path else None
        target_codes: list[str] | None = None
        if self.coverage_manifest_enabled:
            target_codes = self._resolve_codes(universe)
            manifest_file = (
                Path(self.coverage_manifest_file)
                if self.coverage_manifest_file
                else coverage_manifest_path(cache)
                if cache is not None
                else None
            )
            if manifest_file is None:
                raise ValueError("启用 coverage manifest 时必须配置 cache_path 或 manifest_file")
            write_coverage_manifest(
                manifest_file,
                universe=self.universe,
                expected_codes=target_codes,
                requested_start=start_s,
                requested_end=end_s,
                sources=self.sources,
                bar_frequency=self.bar_frequency,
            )
        if cache and cache.exists() and self.use_cache_if_exists:
            size_mb = cache.stat().st_size / (1024 * 1024)
            logger.info("从缓存加载: %s (约 %.0f MB，读取中...)", cache, size_mb)
            cached = pd.read_parquet(cache)
            logger.info("缓存已读入: %d 行", len(cached))
            if self.coverage_manifest_enabled or self._is_intraday_bar():
                cached = self._maybe_fill_missing_universe(
                    cached, cache, start_s=start_s, end_s=end_s, universe=universe
                )
            if not self._is_intraday_bar() and self.incremental_update:
                cached = self._maybe_incremental_update(
                    cached, cache, start_s=start_s, end_s=end_s, universe=universe
                )
            cached = self._maybe_rehydrate_metadata(
                cached, cache, start_s=start_s, end_s=end_s
            )
            cached = self._carry_forward_cached_financials(cached, cache)
            cached = self._maybe_enrich_financials(cached, cache, start_s=start_s)
            return self._filter_cached(cached, start_s, end_s, universe)

        codes = target_codes or self._resolve_codes(universe)
        out = self._fetch_and_build(
            codes,
            start_s,
            end_s,
            cache=cache if self._should_checkpoint(cache) else None,
        )
        out = carry_forward_financials(out)
        out = self._maybe_enrich_financials(out, cache, start_s=start_s)
        if cache and not self._should_checkpoint(cache):
            cache.parent.mkdir(parents=True, exist_ok=True)
            out.to_parquet(cache, index=False)
            logger.info("已写入缓存 %s (%d 行)", cache, len(out))
        elif cache and self._should_checkpoint(cache) and cache.exists():
            logger.info(
                "已写入缓存 %s (%d 行, %d 只)",
                cache,
                len(out),
                out["code"].nunique(),
            )
        return self._filter_cached(out, start_s, end_s, universe)

    def _build_fetcher(self) -> MultiSourceFetcher:
        return build_fetcher(
            self.sources,
            sleep_range=self.sleep_range,
            tushare_token=self.tushare_token,
            enable_circuit_breaker=self.enable_circuit_breaker,
            circuit_fail_threshold=self.circuit_fail_threshold,
            circuit_cooldown_seconds=self.circuit_cooldown_seconds,
            supplement_missing_fields=self.supplement_missing_fields,
            supplement_missing_dates=self.supplement_missing_dates,
            supplement_max_sources=self.supplement_max_sources,
            in_memory_cache_ttl_seconds=self.in_memory_cache_ttl_seconds,
            ensure_akshare_backup=self.ensure_akshare_backup,
            bypass_proxy=self.bypass_proxy_for_domestic,
            baostock_frequency=self.bar_frequency,
        )

    def _fetch_and_build(
        self,
        codes: List[str],
        start_s: str,
        end_s: str,
        *,
        fetcher: MultiSourceFetcher | None = None,
        st_map: dict | None = None,
        industry_map: dict | None = None,
        cache: Path | None = None,
        checkpoint_base: pd.DataFrame | None = None,
    ) -> pd.DataFrame:
        fetcher = fetcher or self._build_fetcher()
        if st_map is None and industry_map is None and self.enrich_industry:
            with domestic_network_session(enabled=self.bypass_proxy_for_domestic):
                st_map, industry_map = self._fetch_metadata_maps(codes)
        st_map = st_map or {}
        industry_map = industry_map or {}

        start_ts, end_ts = self._quote_range_bounds(start_s, end_s)
        frames: list[pd.DataFrame] = []
        checkpoint_enabled = self._should_checkpoint(cache)
        accumulated = checkpoint_base.copy() if checkpoint_base is not None else None
        last_success: tuple[int, str] | None = None
        last_checkpoint_index = 0
        if accumulated is not None:
            accumulated["date"] = pd.to_datetime(accumulated["date"])
        for i, code in enumerate(codes, 1):
            try:
                raw = fetcher.fetch_daily(code, start_s, end_s)
                raw["date"] = pd.to_datetime(raw["date"])
                raw = raw[(raw["date"] >= start_ts) & (raw["date"] <= end_ts)]
                if raw.empty:
                    logger.warning(
                        "[%d/%d] %s 在 %s~%s 无有效行情（接口可能只返回到更早日期）",
                        i,
                        len(codes),
                        code,
                        start_s,
                        end_s,
                    )
                    continue
                raw["adj_factor"] = 1.0
                raw = apply_metadata_to_prices(raw, st_map, industry_map)
                frames.append(raw)
                last_success = (i, code)
                if checkpoint_enabled and cache is not None:
                    accumulated = (
                        self._merge_price_frames(accumulated, raw)
                        if accumulated is not None
                        else raw.copy()
                    )
                    if self._checkpoint_due(index=i, total=len(codes)):
                        self._persist_checkpoint(
                            cache,
                            accumulated,
                            code=code,
                            index=i,
                            total=len(codes),
                        )
                        last_checkpoint_index = i
            except Exception as e:
                logger.warning("[%d/%d] %s 跳过: %s", i, len(codes), code, e)
            if i % 20 == 0:
                logger.info("进度 %d/%d", i, len(codes))

        if (
            checkpoint_enabled
            and cache is not None
            and accumulated is not None
            and last_success is not None
            and last_checkpoint_index != last_success[0]
        ):
            last_success_index, last_success_code = last_success
            self._persist_checkpoint(
                cache,
                accumulated,
                code=last_success_code,
                index=last_success_index,
                total=len(codes),
            )

        if not frames:
            if checkpoint_enabled and accumulated is not None and not accumulated.empty:
                return accumulated[self._result_columns(accumulated)]
            raise RuntimeError("未获取到任何股票行情，请检查网络或股票池配置")

        out = pd.concat(frames, ignore_index=True)
        out = self._maybe_tushare_enrich_bulk(out, codes, start_s, end_s)
        out = out[self._result_columns(out)]
        if checkpoint_enabled and accumulated is not None:
            return accumulated[self._result_columns(accumulated)]
        return out

    @staticmethod
    def _result_columns(frame: pd.DataFrame) -> list[str]:
        return REQUIRED_COLUMNS + [
            column for column in PRICE_LINEAGE_COLUMNS if column in frame.columns
        ]

    @staticmethod
    def _codes_missing_on_date(
        frame: pd.DataFrame,
        as_of: pd.Timestamp,
        codes: list[str],
    ) -> list[str]:
        day = frame[frame["date"] == pd.Timestamp(as_of)]
        present = set(day["code"].astype(str).map(normalize_stock_code))
        return [c for c in codes if c not in present]

    @staticmethod
    def _is_intraday_bar_frequency(freq: str) -> bool:
        return str(freq).lower() not in ("d", "day", "daily")

    def _is_intraday_bar(self) -> bool:
        return self._is_intraday_bar_frequency(self.bar_frequency)

    def _maybe_fill_missing_universe(
        self,
        cached: pd.DataFrame,
        cache: Path,
        *,
        start_s: str,
        end_s: str,
        universe: Optional[Iterable[str]],
    ) -> pd.DataFrame:
        """coverage/分钟线：按权威股票池补拉缓存缺失标的的全区间。"""
        out = cached.copy()
        out["date"] = pd.to_datetime(out["date"])
        target_codes = self._resolve_codes(universe)
        cached_codes = set(out["code"].astype(str).map(normalize_stock_code).unique())
        missing = [c for c in target_codes if c not in cached_codes]
        if not missing:
            logger.info(
                "缓存已覆盖目标股票池 %d 只，跳过拉取",
                len(target_codes),
            )
            return out

        logger.info(
            "增量补拉缺失股票 %d/%d 只（%s ~ %s）",
            len(missing),
            len(target_codes),
            start_s,
            end_s,
        )
        try:
            delta = self._fetch_and_build(
                missing,
                start_s,
                end_s,
                cache=cache if self._should_checkpoint(cache) else None,
                checkpoint_base=out if self._should_checkpoint(cache) else None,
            )
        except RuntimeError as e:
            logger.warning("缺失股票补拉无新数据: %s", e)
            if self._should_checkpoint(cache) and cache.exists():
                return pd.read_parquet(cache)
            return out
        if delta.empty:
            logger.info("缺失股票补拉返回 0 行，保持原缓存")
            return out

        if self._should_checkpoint(cache):
            merged = pd.read_parquet(cache)
            logger.info(
                "补拉完成 %s: 共 %d 行, %d 只",
                cache,
                len(merged),
                merged["code"].nunique(),
            )
            return merged

        merged = self._merge_price_frames(out, delta)
        cache.parent.mkdir(parents=True, exist_ok=True)
        merged.to_parquet(cache, index=False)
        logger.info(
            "补拉写入 %s: +%d 行, 共 %d 行, %d 只",
            cache,
            len(delta),
            len(merged),
            merged["code"].nunique(),
        )
        return merged

    def _maybe_incremental_update(
        self,
        cached: pd.DataFrame,
        cache: Path,
        *,
        start_s: str,
        end_s: str,
        universe: Optional[Iterable[str]],
    ) -> pd.DataFrame:
        """缓存存在时，仅拉取末日后至目标交易日的缺口 K 线并合并写回（日线）。"""
        if self._is_intraday_bar():
            return self._maybe_fill_missing_universe(
                cached, cache, start_s=start_s, end_s=end_s, universe=universe
            )
        out = cached.copy()
        out["date"] = pd.to_datetime(out["date"])
        if out.empty:
            return out

        calendar_end = latest_trading_day(end_s)
        if self.incremental_through_signal_day:
            target_end = signal_reference_trading_day(end_s)
            if target_end < calendar_end:
                logger.info(
                    "盘前增量：补数目标=%s（上一已收盘交易日，日历日=%s）",
                    target_end.strftime("%Y-%m-%d"),
                    calendar_end.strftime("%Y-%m-%d"),
                )
        else:
            target_end = calendar_end
        cache_max = out["date"].max()
        codes = sorted(out["code"].astype(str).map(normalize_stock_code).unique())

        if self.coverage_manifest_enabled and cache_max >= target_end:
            logger.info(
                "PIT coverage 模式已到目标交易日 %s；"
                "历史成分并集不要求全部在末日有行情，逐日缺口交由 coverage 审计",
                target_end.strftime("%Y-%m-%d"),
            )
            return out

        missing_on_target = self._codes_missing_on_date(out, target_end, codes)
        if cache_max >= target_end:
            if not missing_on_target:
                logger.info(
                    "缓存已含最新交易日 %s（%d 只），跳过增量拉取",
                    cache_max.strftime("%Y-%m-%d"),
                    len(codes),
                )
                return out
            day_s = target_end.strftime("%Y-%m-%d")
            logger.info(
                "补缺口 %s: %d/%d 只缺失",
                day_s,
                len(missing_on_target),
                len(codes),
            )
            try:
                delta = self._fetch_and_build(missing_on_target, day_s, day_s)
            except RuntimeError as e:
                logger.warning("缺口补拉无新数据: %s", e)
                return out
            if delta.empty:
                logger.info("缺口补拉返回 0 行，保持原缓存")
                return out
            merged = self._merge_price_frames(out, delta)
            cache.parent.mkdir(parents=True, exist_ok=True)
            merged.to_parquet(cache, index=False)
            logger.info(
                "缺口写入 %s: +%d 行, 共 %d 行, %s 覆盖 %d 只",
                cache,
                len(delta),
                len(merged),
                day_s,
                merged[merged["date"] == target_end]["code"].nunique(),
            )
            return merged

        incr_start = next_trading_day_after(cache_max).strftime("%Y-%m-%d")
        incr_end = target_end.strftime("%Y-%m-%d")
        if pd.Timestamp(incr_start) > target_end:
            return out

        logger.info(
            "增量更新 %s ~ %s（%d 只，缓存末=%s）",
            incr_start,
            incr_end,
            len(codes),
            cache_max.strftime("%Y-%m-%d"),
        )

        try:
            delta = self._fetch_and_build(codes, incr_start, incr_end)
        except RuntimeError as e:
            logger.warning("增量拉取无新数据: %s", e)
            return out

        if delta.empty:
            logger.info("增量拉取返回 0 行，保持原缓存")
            return out

        merged = self._merge_price_frames(out, delta)
        cache.parent.mkdir(parents=True, exist_ok=True)
        merged.to_parquet(cache, index=False)
        logger.info(
            "增量写入 %s: +%d 行, 共 %d 行, 最新 %s",
            cache,
            len(delta),
            len(merged),
            merged["date"].max().strftime("%Y-%m-%d"),
        )
        return merged

    @staticmethod
    def _merge_price_frames(base: pd.DataFrame, delta: pd.DataFrame) -> pd.DataFrame:
        merged = pd.concat([base, delta], ignore_index=True)
        merged["date"] = pd.to_datetime(merged["date"])
        merged["code"] = merged["code"].astype(str).map(normalize_stock_code)
        merged = merged.drop_duplicates(subset=["date", "code"], keep="last")
        merged = merged.sort_values(["code", "date"]).reset_index(drop=True)
        # Incremental quote rows do not contain financial columns. Carry the
        # last disclosed PIT snapshot into those rows before callers persist
        # the merged cache, otherwise a subsequent process reads nulls.
        return carry_forward_financials(merged)

    def _carry_forward_cached_financials(
        self, df: pd.DataFrame, cache: Path
    ) -> pd.DataFrame:
        """Repair and persist legacy caches whose latest financial rows are null."""
        if not self.enrich_financials or df.empty:
            return carry_forward_financials(df)

        needs_before = needs_financial_enrich(
            df,
            min_latest_coverage=self.financial_min_latest_coverage,
            min_metrics_per_stock=self.financial_min_metrics_per_stock,
        )
        out = carry_forward_financials(df)
        if not needs_before:
            return out

        needs_after = needs_financial_enrich(
            out,
            min_latest_coverage=self.financial_min_latest_coverage,
            min_metrics_per_stock=self.financial_min_metrics_per_stock,
        )
        if needs_after or not self.persist_metadata_to_cache:
            return out

        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(f"{cache.suffix}.tmp")
        out.to_parquet(tmp, index=False)
        tmp.replace(cache)
        logger.info("已将延续后的财务快照回写到 %s", cache)
        return out

    def _fetch_metadata_maps(self, codes: List[str]) -> tuple[dict[str, bool], dict[str, str]]:
        if not self.enrich_industry:
            return {}, {}
        try:
            return build_metadata_maps(
                codes,
                tushare_token=self.tushare_token,
                max_industry_boards=self.max_industry_boards,
                prefer_tushare=self.use_tushare_metadata,
                akshare_fallback=self.tushare_akshare_fallback,
            )
        except Exception as e:
            logger.warning("元数据 enrichment 失败: %s", e)
            return {}, {}

    def _maybe_enrich_financials(
        self,
        df: pd.DataFrame,
        cache: Path | None,
        *,
        start_s: str,
    ) -> pd.DataFrame:
        if not self.enrich_financials or df.empty:
            return df
        needs = needs_financial_enrich(
            df,
            min_latest_coverage=self.financial_min_latest_coverage,
            min_metrics_per_stock=self.financial_min_metrics_per_stock,
        )
        refresh_due = bool(
            cache is not None
            and financial_refresh_due(
                cache, refresh_days=self.financial_refresh_days
            )
        )
        if not needs and not refresh_due:
            return df
        codes = sorted(df["code"].astype(str).map(normalize_stock_code).unique())
        reason = "覆盖率/PIT 血缘不完整" if needs else "定期刷新到期"
        logger.info("财务快照%s，正在更新 (%d 只)...", reason, len(codes))
        with domestic_network_session(enabled=self.financial_bypass_proxy):
            try:
                out = enrich_prices_with_financials(
                    df,
                    codes,
                    start_date=start_s,
                    token=self.tushare_token,
                    announcement_lag_days=self.financial_announcement_lag_days,
                    providers=self.financial_providers,
                    min_latest_coverage=self.financial_min_latest_coverage,
                    min_metrics_per_stock=self.financial_min_metrics_per_stock,
                    strict=self.financial_strict and needs,
                    panel_cache_path=self.financial_panel_path,
                )
            except FinancialDataError:
                logger.exception("财务快照更新后仍不满足策略契约")
                raise
        if self.persist_metadata_to_cache and cache is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            out.to_parquet(cache, index=False)
            logger.info("已回写财务指标到 %s", cache)
        coverage = latest_financial_coverage(
            out, min_metrics_per_stock=self.financial_min_metrics_per_stock
        )
        if (
            cache is not None
            and out.attrs.get("financial_refresh_succeeded", False)
            and coverage >= self.financial_min_latest_coverage
        ):
            write_financial_manifest(
                cache, providers=self.financial_providers, coverage=coverage
            )
        return out

    def _maybe_rehydrate_metadata(
        self,
        df: pd.DataFrame,
        cache: Path,
        *,
        start_s: str,
        end_s: str,
    ) -> pd.DataFrame:
        if not self.enrich_industry or not self.rehydrate_cache_metadata:
            return df
        needs = metadata_needs_refresh(df) or (
            self.use_tushare_metadata and needs_tushare_daily_enrich(df)
        )
        if not needs:
            return df
        codes = sorted(df["code"].astype(str).map(normalize_stock_code).unique())
        logger.info("缓存元数据不完整，正在补全 (%d 只)...", len(codes))
        out = df
        with domestic_network_session(enabled=self.bypass_proxy_for_domestic):
            if self.use_tushare_metadata and resolve_tushare_token(self.tushare_token):
                out = enrich_prices_with_tushare(
                    out,
                    codes,
                    start_s,
                    end_s,
                    token=self.tushare_token,
                    use_st_periods=self.tushare_use_st_periods,
                    use_suspend=self.tushare_use_suspend,
                    use_adj_factor=self.tushare_use_adj_factor,
                    akshare_fallback=self.tushare_akshare_fallback,
                    max_industry_boards=self.max_industry_boards,
                )
            elif self.tushare_akshare_fallback:
                from .metadata import enrich_with_akshare_metadata

                out = enrich_with_akshare_metadata(
                    out, codes, max_industry_boards=self.max_industry_boards
                )
            else:
                st_map, industry_map = self._fetch_metadata_maps(codes)
                if st_map or industry_map:
                    out = apply_metadata_to_prices(out, st_map, industry_map)
        if self.persist_metadata_to_cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            out.to_parquet(cache, index=False)
            logger.info("已回写补全后的元数据到 %s", cache)
        return out

    def _maybe_tushare_enrich_bulk(
        self,
        df: pd.DataFrame,
        codes: List[str],
        start_s: str,
        end_s: str,
    ) -> pd.DataFrame:
        if not self.use_tushare_metadata or not self.enrich_industry:
            return df
        if not resolve_tushare_token(self.tushare_token):
            return df
        return enrich_prices_with_tushare(
            df,
            codes,
            start_s,
            end_s,
            token=self.tushare_token,
            use_st_periods=self.tushare_use_st_periods,
            use_suspend=self.tushare_use_suspend,
            use_adj_factor=self.tushare_use_adj_factor,
            akshare_fallback=self.tushare_akshare_fallback,
            max_industry_boards=self.max_industry_boards,
        )

    def _resolve_codes(self, universe: Optional[Iterable[str]]) -> List[str]:
        if universe is not None:
            return sorted({str(c) for c in universe})
        if self.codes:
            return list(self.codes)
        return resolve_universe(
            self.universe,
            max_stocks=self.max_stocks,
        )

    def _filter_cached(
        self,
        df: pd.DataFrame,
        start: str,
        end: str,
        universe: Optional[Iterable[str]],
    ) -> pd.DataFrame:
        out = df.copy()
        out["date"] = pd.to_datetime(out["date"])
        start_ts, end_ts = self._quote_range_bounds(start, end)
        out = out[(out["date"] >= start_ts) & (out["date"] <= end_ts)]
        if universe is not None:
            out = out[out["code"].isin(set(universe))]
        return out.reset_index(drop=True)
