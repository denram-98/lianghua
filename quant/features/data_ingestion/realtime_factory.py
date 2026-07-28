"""统一实时行情管理器构造。"""
from __future__ import annotations

import os
from typing import Any

from quant.data import RealtimeFetcherManager, build_realtime_manager
from quant.data.proxy_policy import bypass_proxy_enabled
from quant.data.source_policy import normalize_realtime_priority

from quant.common.config import load_data_config, load_ops_config


def build_realtime_from_data_config(
    cfg: dict[str, Any] | None = None,
) -> RealtimeFetcherManager:
    cfg = cfg if cfg is not None else load_data_config()
    rt = cfg.get("realtime", {})
    token = cfg.get("tushare_token") or os.environ.get("TUSHARE_TOKEN")
    priority = normalize_realtime_priority(
        rt.get("source_priority"),
        tushare_token=token,
    )
    return build_realtime_manager(
        source_priority=priority,
        tushare_token=token,
        enable_circuit_breaker=bool(rt.get("enable_circuit_breaker", True)),
        circuit_fail_threshold=int(rt.get("circuit_fail_threshold", 3)),
        circuit_cooldown_seconds=float(rt.get("circuit_cooldown_seconds", 120)),
        supplement_missing_fields=bool(rt.get("supplement_missing_fields", True)),
        supplement_max_sources=int(rt.get("supplement_max_sources", 1)),
        quote_cache_ttl_seconds=float(rt.get("quote_cache_ttl_seconds", 30)),
        source_cache_ttl_seconds=float(rt.get("source_cache_ttl_seconds", 600)),
        bypass_proxy=bypass_proxy_enabled(cfg),
    )


def build_realtime_for_monitor(
    ops: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> RealtimeFetcherManager:
    """盘中监控专用：轻量实时源，默认不补字段。"""
    cfg = cfg if cfg is not None else load_data_config()
    ops = ops if ops is not None else load_ops_config()
    mon = ops.get("monitor", {})
    rt = cfg.get("realtime", {})
    token = cfg.get("tushare_token") or os.environ.get("TUSHARE_TOKEN")
    priority = mon.get("realtime_source_priority") or rt.get("source_priority")
    supplement = bool(mon.get("realtime_supplement_fields", False))
    return build_realtime_manager(
        source_priority=normalize_realtime_priority(priority, tushare_token=token),
        tushare_token=token,
        enable_circuit_breaker=bool(rt.get("enable_circuit_breaker", True)),
        circuit_fail_threshold=int(rt.get("circuit_fail_threshold", 3)),
        circuit_cooldown_seconds=float(rt.get("circuit_cooldown_seconds", 120)),
        supplement_missing_fields=supplement,
        supplement_max_sources=int(rt.get("supplement_max_sources", 1)),
        quote_cache_ttl_seconds=float(rt.get("quote_cache_ttl_seconds", 30)),
        source_cache_ttl_seconds=float(rt.get("source_cache_ttl_seconds", 600)),
        bypass_proxy=bypass_proxy_enabled(cfg),
    )


def build_realtime_for_open(
    cfg: dict[str, Any] | None = None,
) -> RealtimeFetcherManager:
    """开盘成交专用：短缓存、多源核验，与盘中现价查询完全隔离。"""
    cfg = cfg if cfg is not None else load_data_config()
    rt = cfg.get("realtime", {})
    open_cfg = rt.get("open_execution", {})
    token = cfg.get("tushare_token") or os.environ.get("TUSHARE_TOKEN")
    priority = open_cfg.get("source_priority") or rt.get("source_priority")
    return build_realtime_manager(
        source_priority=normalize_realtime_priority(priority, tushare_token=token),
        tushare_token=token,
        enable_circuit_breaker=bool(rt.get("enable_circuit_breaker", True)),
        circuit_fail_threshold=int(rt.get("circuit_fail_threshold", 3)),
        circuit_cooldown_seconds=float(rt.get("circuit_cooldown_seconds", 120)),
        supplement_missing_fields=True,
        supplement_max_sources=max(
            1,
            int(open_cfg.get("supplement_max_sources", 5)),
        ),
        quote_cache_ttl_seconds=float(open_cfg.get("quote_cache_ttl_seconds", 0)),
        source_cache_ttl_seconds=float(open_cfg.get("source_cache_ttl_seconds", 5)),
        bypass_proxy=bypass_proxy_enabled(cfg),
    )
