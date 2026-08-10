"""统一 RealDataLoader 构造（单一实现）。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from quant.common.config import get_repo_root, load_data_config, resolve_repo_path
from quant.data import RealDataLoader
from quant.data.proxy_policy import bypass_proxy_enabled
from quant.data.source_policy import normalize_daily_sources


def build_real_data_loader(
    *,
    universe: str = "csi300",
    codes: list[str] | None = None,
    sources: list[str] | None = None,
    tushare_token: str | None = None,
    sleep_range: tuple[float, float] | None = None,
    enable_circuit_breaker: bool = True,
    circuit_fail_threshold: int = 3,
    circuit_cooldown_seconds: float = 120.0,
    supplement_missing_fields: bool = True,
    supplement_missing_dates: bool = True,
    supplement_max_sources: int = 1,
    in_memory_cache_ttl_seconds: float = 300.0,
    bypass_proxy_for_domestic: bool = True,
    max_stocks: int | None = None,
    cache_path: Path | None = None,
    use_cache_if_exists: bool = True,
    incremental_update: bool = True,
    incremental_through_signal_day: bool = True,
    enrich_financials: bool = True,
    financial_announcement_lag_days: int = 1,
    financial_providers: tuple[str, ...] = ("tushare", "akshare"),
    financial_min_latest_coverage: float = 0.80,
    financial_min_metrics_per_stock: int = 3,
    financial_refresh_days: int = 7,
    financial_strict: bool = True,
    financial_panel_path: Path | None = None,
    financial_bypass_proxy: bool = False,
    rehydrate_cache_metadata: bool = True,
    enrich_industry: bool = True,
    use_tushare_metadata: bool = True,
    tushare_use_st_periods: bool = True,
    tushare_use_suspend: bool = True,
    tushare_use_adj_factor: bool = True,
    tushare_akshare_fallback: bool = True,
    ensure_akshare_backup: bool = True,
    bar_frequency: str = "d",
    checkpoint_per_symbol: bool = False,
    checkpoint_interval_symbols: int = 1,
    coverage_manifest_enabled: bool = False,
    coverage_manifest_file: Path | None = None,
) -> RealDataLoader:
    token = tushare_token or os.environ.get("TUSHARE_TOKEN")
    normalized_sources = normalize_daily_sources(
        sources,
        tushare_token=token,
        ensure_akshare_backup=ensure_akshare_backup,
    )
    kwargs: dict[str, Any] = dict(
        universe=universe,
        codes=codes,
        sources=normalized_sources,
        tushare_token=token,
        enable_circuit_breaker=enable_circuit_breaker,
        circuit_fail_threshold=circuit_fail_threshold,
        circuit_cooldown_seconds=circuit_cooldown_seconds,
        supplement_missing_fields=supplement_missing_fields,
        supplement_missing_dates=supplement_missing_dates,
        supplement_max_sources=supplement_max_sources,
        in_memory_cache_ttl_seconds=in_memory_cache_ttl_seconds,
        max_stocks=max_stocks,
        cache_path=cache_path,
        use_cache_if_exists=use_cache_if_exists,
        incremental_update=incremental_update,
        incremental_through_signal_day=incremental_through_signal_day,
        enrich_financials=enrich_financials,
        financial_announcement_lag_days=financial_announcement_lag_days,
        financial_providers=financial_providers,
        financial_min_latest_coverage=financial_min_latest_coverage,
        financial_min_metrics_per_stock=financial_min_metrics_per_stock,
        financial_refresh_days=financial_refresh_days,
        financial_strict=financial_strict,
        financial_panel_path=financial_panel_path,
        financial_bypass_proxy=financial_bypass_proxy,
        rehydrate_cache_metadata=rehydrate_cache_metadata,
        enrich_industry=enrich_industry,
        use_tushare_metadata=use_tushare_metadata,
        tushare_use_st_periods=tushare_use_st_periods,
        tushare_use_suspend=tushare_use_suspend,
        tushare_use_adj_factor=tushare_use_adj_factor,
        tushare_akshare_fallback=tushare_akshare_fallback,
        ensure_akshare_backup=ensure_akshare_backup,
        bypass_proxy_for_domestic=bypass_proxy_for_domestic,
        bar_frequency=bar_frequency,
        checkpoint_per_symbol=checkpoint_per_symbol,
        checkpoint_interval_symbols=checkpoint_interval_symbols,
        coverage_manifest_enabled=coverage_manifest_enabled,
        coverage_manifest_file=coverage_manifest_file,
    )
    if sleep_range is not None:
        kwargs["sleep_range"] = sleep_range
    return RealDataLoader(**kwargs)


def build_real_data_loader_from_data_cfg(
    cfg: dict[str, Any] | None = None,
    *,
    universe: str | None = None,
    codes: list[str] | None = None,
    max_stocks: int | None = None,
    cache_path: Path | None = None,
    use_cache_if_exists: bool = True,
    force_refresh: bool = False,
    morning_mode: bool = False,
) -> RealDataLoader:
    """从 config/data.yaml 构造加载器。"""
    cfg = cfg if cfg is not None else load_data_config()
    out_cfg = cfg.get("output", {})
    out_dir = get_repo_root() / out_cfg.get("dir", "data/prices")
    out_file = cache_path or (out_dir / out_cfg.get("filename", "prices.parquet"))

    sleep = cfg.get("sleep_range", [0.4, 1.2])
    sleep_range = (float(sleep[0]), float(sleep[1]))
    fcfg = cfg.get("fetcher", {})
    m = cfg.get("metadata") or {}
    fnc = cfg.get("financial") or {}
    coverage = cfg.get("coverage") or {}

    uni = universe or cfg.get("universe", "csi300")
    code_list = codes
    if code_list is None and uni == "custom":
        code_list = cfg.get("codes") or None

    bar_freq = str(fcfg.get("bar_frequency", "d"))
    checkpoint_default = bar_freq.lower() not in ("d", "day", "daily")

    return build_real_data_loader(
        universe=uni,
        codes=code_list,
        sources=cfg.get("sources"),
        tushare_token=cfg.get("tushare_token"),
        sleep_range=sleep_range,
        enable_circuit_breaker=bool(fcfg.get("enable_circuit_breaker", True)),
        circuit_fail_threshold=int(fcfg.get("circuit_fail_threshold", 3)),
        circuit_cooldown_seconds=float(fcfg.get("circuit_cooldown_seconds", 120)),
        supplement_missing_fields=bool(fcfg.get("supplement_missing_fields", True)),
        supplement_missing_dates=bool(fcfg.get("supplement_missing_dates", True)),
        supplement_max_sources=int(fcfg.get("supplement_max_sources", 1)),
        in_memory_cache_ttl_seconds=float(fcfg.get("in_memory_cache_ttl_seconds", 300)),
        max_stocks=max_stocks if max_stocks is not None else cfg.get("max_stocks"),
        cache_path=out_file,
        use_cache_if_exists=use_cache_if_exists and not force_refresh,
        incremental_update=bool(fcfg.get("incremental_update", True)) and not force_refresh,
        incremental_through_signal_day=bool(fcfg.get("incremental_through_signal_day", True)),
        enrich_financials=bool(fnc.get("enabled", True)),
        financial_announcement_lag_days=int(fnc.get("announcement_lag_days", 1)),
        financial_providers=tuple(fnc.get("providers", ["tushare", "akshare"])),
        financial_min_latest_coverage=float(fnc.get("min_latest_coverage", 0.80)),
        financial_min_metrics_per_stock=int(fnc.get("min_metrics_per_stock", 3)),
        financial_refresh_days=int(fnc.get("refresh_days", 7)),
        financial_strict=bool(fnc.get("strict", True)),
        financial_panel_path=(
            resolve_repo_path(str(fnc["panel_path"]))
            if fnc.get("panel_path")
            else None
        ),
        financial_bypass_proxy=bool(fnc.get("bypass_proxy", False)),
        rehydrate_cache_metadata=not morning_mode,
        enrich_industry=bool(cfg.get("enrich_industry", True)),
        use_tushare_metadata=m.get("provider", "tushare") == "tushare",
        tushare_use_st_periods=bool(m.get("use_st_periods", True)),
        tushare_use_suspend=bool(m.get("use_suspend", True)),
        tushare_use_adj_factor=bool(m.get("use_adj_factor", True)),
        tushare_akshare_fallback=bool(m.get("akshare_fallback", True)),
        ensure_akshare_backup=bool(cfg.get("ensure_akshare_backup", True)),
        bypass_proxy_for_domestic=bypass_proxy_enabled(cfg),
        bar_frequency=bar_freq,
        checkpoint_per_symbol=bool(fcfg.get("checkpoint_per_symbol", checkpoint_default)),
        checkpoint_interval_symbols=int(
            fcfg.get("checkpoint_interval_symbols", 1)
        ),
        coverage_manifest_enabled=bool(coverage.get("write_manifest", False)),
        coverage_manifest_file=(
            resolve_repo_path(str(coverage["manifest_path"]))
            if coverage.get("manifest_path")
            else None
        ),
    )


def build_real_data_loader_from_experiment(
    data_section: dict[str, Any] | None = None,
) -> RealDataLoader:
    """从 experiment.yaml 的 data 段构造加载器。"""
    from quant.common.config import load_experiment

    d = data_section if data_section is not None else load_experiment()["data"]
    repo = get_repo_root()
    cache_dir = repo / d.get("cache_dir", "data/prices")
    cache_file = cache_dir / d.get("cache_file", "prices.parquet")
    fcfg = d.get("fetcher", {})
    m = d.get("metadata") or {}
    fnc = d.get("financial") or {}
    coverage = d.get("coverage") or {}

    return build_real_data_loader(
        universe=d.get("universe", "csi300"),
        codes=d.get("codes") or None,
        sources=d.get("sources"),
        tushare_token=d.get("tushare_token"),
        enable_circuit_breaker=bool(fcfg.get("enable_circuit_breaker", True)),
        circuit_fail_threshold=int(fcfg.get("circuit_fail_threshold", 3)),
        circuit_cooldown_seconds=float(fcfg.get("circuit_cooldown_seconds", 120)),
        supplement_missing_fields=bool(fcfg.get("supplement_missing_fields", True)),
        supplement_missing_dates=bool(fcfg.get("supplement_missing_dates", True)),
        supplement_max_sources=int(fcfg.get("supplement_max_sources", 1)),
        in_memory_cache_ttl_seconds=float(fcfg.get("in_memory_cache_ttl_seconds", 300)),
        max_stocks=d.get("max_stocks"),
        cache_path=cache_file,
        use_cache_if_exists=cache_file.exists(),
        incremental_update=bool(fcfg.get("incremental_update", True)),
        incremental_through_signal_day=bool(
            fcfg.get("incremental_through_signal_day", True)
        ),
        enrich_financials=bool(fnc.get("enabled", False)),
        financial_announcement_lag_days=int(fnc.get("announcement_lag_days", 1)),
        financial_providers=tuple(fnc.get("providers", ["tushare", "akshare"])),
        financial_min_latest_coverage=float(fnc.get("min_latest_coverage", 0.80)),
        financial_min_metrics_per_stock=int(fnc.get("min_metrics_per_stock", 3)),
        financial_refresh_days=int(fnc.get("refresh_days", 7)),
        financial_strict=bool(fnc.get("strict", True)),
        financial_panel_path=(
            resolve_repo_path(str(fnc["panel_path"]))
            if fnc.get("panel_path")
            else None
        ),
        financial_bypass_proxy=bool(fnc.get("bypass_proxy", False)),
        enrich_industry=False,
        use_tushare_metadata=m.get("provider", "tushare") == "tushare",
        tushare_use_st_periods=bool(m.get("use_st_periods", True)),
        tushare_use_suspend=bool(m.get("use_suspend", True)),
        tushare_use_adj_factor=bool(m.get("use_adj_factor", True)),
        tushare_akshare_fallback=bool(m.get("akshare_fallback", True)),
        ensure_akshare_backup=bool(d.get("ensure_akshare_backup", True)),
        bar_frequency=str(fcfg.get("bar_frequency", "d")),
        checkpoint_per_symbol=bool(
            fcfg.get("checkpoint_per_symbol", False)
        ),
        checkpoint_interval_symbols=int(
            fcfg.get("checkpoint_interval_symbols", 1)
        ),
        coverage_manifest_enabled=bool(coverage.get("write_manifest", False)),
        coverage_manifest_file=(
            resolve_repo_path(str(coverage["manifest_path"]))
            if coverage.get("manifest_path")
            else None
        ),
    )
