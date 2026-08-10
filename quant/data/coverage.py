"""研究行情覆盖契约：权威股票池、交易日矩阵、来源血缘与 fail-closed。"""
from __future__ import annotations

import json
import hashlib
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from .calendar import latest_trading_day, trading_days_between
from .codes import normalize_stock_code


COVERAGE_MANIFEST_SCHEMA_VERSION = 2
COVERAGE_CACHE_AUDIT_SCHEMA_VERSION = 2
PRICE_LINEAGE_COLUMNS = (
    "price_source",
    "status_source",
    "fallback_sources",
)


def coverage_manifest_path(cache_path: str | Path) -> Path:
    """返回行情缓存对应的权威股票池清单路径。"""
    cache = Path(cache_path)
    return cache.with_name(f"{cache.stem}.coverage.json")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    tmp = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _inspect_bound_parquet(parquet_file: Any) -> dict[str, Any]:
    """分批读取绑定字段；终结证据只以实际 Parquet 内容为准。"""
    observed_codes: set[str] = set()
    source_counts: dict[str, int] = {}
    status_source_counts: dict[str, int] = {}
    price_lineage_rows = 0
    status_lineage_rows = 0
    invalid_date_rows = 0
    observed_start: pd.Timestamp | None = None
    observed_end: pd.Timestamp | None = None
    for batch in parquet_file.iter_batches(
        columns=["date", "code", "price_source", "status_source"],
        batch_size=500_000,
    ):
        frame = batch.to_pandas()
        dates = pd.to_datetime(frame["date"], errors="coerce")
        invalid_date_rows += int(dates.isna().sum())
        valid_dates = dates.dropna()
        if not valid_dates.empty:
            batch_start = pd.Timestamp(valid_dates.min())
            batch_end = pd.Timestamp(valid_dates.max())
            observed_start = (
                batch_start
                if observed_start is None
                else min(observed_start, batch_start)
            )
            observed_end = (
                batch_end
                if observed_end is None
                else max(observed_end, batch_end)
            )
        codes = frame["code"].dropna().astype(str)
        observed_codes.update(
            normalize_stock_code(value) for value in codes.unique()
        )
        for column, counts, counter_name in (
            ("price_source", source_counts, "price"),
            ("status_source", status_source_counts, "status"),
        ):
            values = (
                frame[column].fillna("").astype(str).str.strip()
            )
            nonempty = values.ne("")
            if counter_name == "price":
                price_lineage_rows += int(nonempty.sum())
            else:
                status_lineage_rows += int(nonempty.sum())
            for name, count in values[nonempty].value_counts().items():
                counts[str(name)] = counts.get(str(name), 0) + int(count)
    total_rows = int(parquet_file.metadata.num_rows)
    return {
        "observed_codes": observed_codes,
        "source_counts": dict(sorted(source_counts.items())),
        "status_source_counts": dict(sorted(status_source_counts.items())),
        "price_source_lineage_ratio": (
            float(price_lineage_rows / total_rows) if total_rows else 0.0
        ),
        "status_source_lineage_ratio": (
            float(status_lineage_rows / total_rows) if total_rows else 0.0
        ),
        "invalid_date_rows": invalid_date_rows,
        "observed_start": observed_start,
        "observed_end": observed_end,
    }


def write_coverage_manifest(
    path: str | Path,
    *,
    universe: str,
    expected_codes: Iterable[str],
    requested_start: str,
    requested_end: str,
    sources: Iterable[str],
    bar_frequency: str,
) -> Path:
    """原子写入一次数据请求的权威股票池与来源清单。

    清单在抓取开始前写入。即使部分股票抓取失败，失败标的仍保留在
    ``expected_codes``，后续研究门禁因此能够识别静默缩池。
    """
    target = Path(path)
    codes = sorted(
        {
            normalize_stock_code(str(code))
            for code in expected_codes
            if str(code).strip()
        }
    )
    if not codes:
        raise ValueError("coverage manifest expected_codes 不能为空")
    payload = {
        "schema_version": COVERAGE_MANIFEST_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "universe": str(universe),
        "membership_mode": "static_snapshot",
        "expected_codes": codes,
        "requested_start": pd.Timestamp(requested_start).strftime("%Y-%m-%d"),
        "requested_end": pd.Timestamp(requested_end).strftime("%Y-%m-%d"),
        "sources": [str(source) for source in sources],
        "bar_frequency": str(bar_frequency),
        "request_status": "requested",
        "cache_binding": None,
        "membership_binding": None,
    }
    _atomic_write_json(target, payload)
    return target


def finalize_coverage_manifest(
    path: str | Path,
    *,
    cache_path: str | Path,
    prices: pd.DataFrame,
    membership_panel_path: str | Path | None = None,
    membership_receipt_path: str | Path | None = None,
) -> Path:
    """把已完成的数据请求绑定到不可替换的实际 Parquet 缓存。

    只有来源血缘完整且来源属于请求清单时才会把 ``request_status`` 改为
    ``complete``。旧缓存不能通过目录名或配置推断来源。
    """
    target = Path(path)
    cache = Path(cache_path)
    payload = load_coverage_manifest(target)
    if not cache.is_file():
        raise ValueError(f"coverage cache 不存在: {cache}")
    if cache.resolve().parent != target.resolve().parent:
        raise ValueError("coverage manifest 与 cache 必须位于同一目录")
    if not isinstance(prices, pd.DataFrame) or prices.empty:
        raise ValueError("coverage finalization prices 不能为空")
    required = {
        "date",
        "code",
        "is_st",
        "is_suspended",
        "price_source",
        "status_source",
    }
    missing = sorted(required - set(prices.columns))
    if missing:
        raise ValueError(
            "coverage finalization 缺少列: " + ", ".join(missing)
        )

    source = prices["price_source"].fillna("").astype(str).str.strip()
    lineage_ratio = float(source.ne("").mean())
    if lineage_ratio < 1.0:
        raise ValueError(
            "coverage finalization 拒绝无来源缓存: "
            f"price_source 完整率 {lineage_ratio:.2%}"
        )
    declared_sources = {
        str(value).strip() for value in payload.get("sources", [])
        if str(value).strip()
    }
    observed_sources = set(source.unique())
    unknown_sources = sorted(observed_sources - declared_sources)
    if unknown_sources:
        raise ValueError(
            "coverage finalization 检测到未声明来源: "
            + ", ".join(unknown_sources)
        )
    status_source = (
        prices["status_source"].fillna("").astype(str).str.strip()
    )
    status_lineage_ratio = float(status_source.ne("").mean())
    if status_lineage_ratio < 1.0:
        raise ValueError(
            "coverage finalization 拒绝无状态来源缓存: "
            f"status_source 完整率 {status_lineage_ratio:.2%}"
        )
    unknown_status_sources = sorted(
        set(status_source.unique()) - declared_sources
    )
    if unknown_status_sources:
        raise ValueError(
            "coverage finalization 检测到未声明状态来源: "
            + ", ".join(unknown_status_sources)
        )

    normalised_codes = {
        normalize_stock_code(str(value))
        for value in prices["code"].dropna().astype(str).unique()
    }
    unexpected_codes = sorted(
        normalised_codes - set(payload["expected_codes"])
    )
    if unexpected_codes:
        raise ValueError(
            "coverage finalization 缓存含权威股票池外代码: "
            + ", ".join(unexpected_codes[:20])
        )
    missing_codes = sorted(
        set(payload["expected_codes"]) - normalised_codes
    )
    if missing_codes:
        raise ValueError(
            "coverage finalization 权威股票池仍有未落盘代码: "
            + ", ".join(missing_codes[:20])
        )

    dates = pd.to_datetime(prices["date"], errors="coerce")
    if dates.isna().any():
        raise ValueError("coverage finalization date 含无效值")
    try:
        import pyarrow.parquet as parquet

        parquet_file = parquet.ParquetFile(cache)
        cache_rows = int(parquet_file.metadata.num_rows)
        cache_columns = list(parquet_file.schema.names)
    except (ImportError, OSError, ValueError) as exc:
        raise ValueError(f"无法读取 coverage Parquet 元数据: {exc}") from exc
    missing_cache_columns = sorted(required - set(cache_columns))
    if missing_cache_columns:
        raise ValueError(
            "coverage cache 落盘文件缺少列: "
            + ", ".join(missing_cache_columns)
        )
    if cache_rows != len(prices):
        raise ValueError(
            "coverage cache 落盘行数与终结输入不一致: "
            f"{cache_rows} != {len(prices)}"
        )
    cache_facts = _inspect_bound_parquet(parquet_file)
    if cache_facts["invalid_date_rows"]:
        raise ValueError("coverage cache 落盘 date 含无效值")
    actual_codes = cache_facts["observed_codes"]
    actual_unexpected_codes = sorted(
        actual_codes - set(payload["expected_codes"])
    )
    if actual_unexpected_codes:
        raise ValueError(
            "coverage cache 落盘含权威股票池外代码: "
            + ", ".join(actual_unexpected_codes[:20])
        )
    actual_missing_codes = sorted(
        set(payload["expected_codes"]) - actual_codes
    )
    if actual_missing_codes:
        raise ValueError(
            "coverage cache 落盘权威股票池仍有未落盘代码: "
            + ", ".join(actual_missing_codes[:20])
        )
    actual_lineage_ratio = cache_facts["price_source_lineage_ratio"]
    if actual_lineage_ratio < 1.0:
        raise ValueError(
            "coverage cache 落盘 price_source 完整率不足: "
            f"{actual_lineage_ratio:.2%}"
        )
    actual_status_lineage_ratio = cache_facts[
        "status_source_lineage_ratio"
    ]
    if actual_status_lineage_ratio < 1.0:
        raise ValueError(
            "coverage cache 落盘 status_source 完整率不足: "
            f"{actual_status_lineage_ratio:.2%}"
        )
    actual_unknown_sources = sorted(
        set(cache_facts["source_counts"]) - declared_sources
    )
    if actual_unknown_sources:
        raise ValueError(
            "coverage cache 落盘含未声明来源: "
            + ", ".join(actual_unknown_sources)
        )
    actual_unknown_status_sources = sorted(
        set(cache_facts["status_source_counts"]) - declared_sources
    )
    if actual_unknown_status_sources:
        raise ValueError(
            "coverage cache 落盘含未声明状态来源: "
            + ", ".join(actual_unknown_status_sources)
        )

    binding: dict[str, Any] = {
        "cache_file": cache.name,
        "cache_sha256": _sha256_file(cache),
        "cache_size_bytes": int(cache.stat().st_size),
        "cache_row_count": cache_rows,
        "cache_columns": cache_columns,
        "observed_row_count": int(len(prices)),
        "observed_code_count": int(len(actual_codes)),
        "observed_start": cache_facts["observed_start"].isoformat(),
        "observed_end": cache_facts["observed_end"].isoformat(),
        "price_source_lineage_ratio": actual_lineage_ratio,
        "status_source_lineage_ratio": actual_status_lineage_ratio,
        "source_counts": cache_facts["source_counts"],
        "status_source_counts": cache_facts["status_source_counts"],
    }
    binding["binding_sha256"] = _canonical_sha256(binding)
    payload["request_status"] = "complete"
    payload["finalized_at"] = (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    payload["cache_binding"] = binding
    if (membership_panel_path is None) != (membership_receipt_path is None):
        raise ValueError(
            "membership panel 和 receipt 必须同时提供或同时省略"
        )
    if membership_panel_path is not None:
        from .membership import (
            load_membership_evidence,
            membership_union_codes,
        )

        membership_panel_file = Path(membership_panel_path)
        membership_receipt_file = Path(membership_receipt_path)
        if (
            membership_panel_file.resolve().parent != target.resolve().parent
            or membership_receipt_file.resolve().parent
            != target.resolve().parent
        ):
            raise ValueError(
                "membership panel、receipt 与 manifest 必须位于同一目录"
            )
        membership, receipt = load_membership_evidence(
            membership_panel_file,
            receipt_path=membership_receipt_file,
            expected_universe=str(payload["universe"]),
        )
        membership_codes = membership_union_codes(membership)
        if membership_codes != sorted(payload["expected_codes"]):
            raise ValueError(
                "coverage expected_codes 必须等于 PIT 历史成分并集"
            )
        expected_sessions = _expected_sessions_from_manifest(payload)
        observed_sessions = _normalise_sessions(
            membership["date"].unique()
        )
        if not observed_sessions.equals(expected_sessions):
            raise ValueError(
                "PIT membership 交易日与 coverage 请求区间不一致"
            )
        membership_binding: dict[str, Any] = {
            "panel_file": membership_panel_file.name,
            "panel_sha256": _sha256_file(membership_panel_file),
            "receipt_file": membership_receipt_file.name,
            "receipt_sha256": _sha256_file(membership_receipt_file),
            "membership_evidence_sha256": receipt["evidence_sha256"],
            "provider": receipt["provider"],
            "endpoint": receipt["endpoint"],
            "session_count": receipt["session_count"],
            "sessions_sha256": receipt["sessions_sha256"],
            "union_code_count": receipt["union_code_count"],
            "inter_session_inference": False,
        }
        membership_binding["binding_sha256"] = _canonical_sha256(
            membership_binding
        )
        payload["membership_mode"] = "point_in_time"
        payload["membership_binding"] = membership_binding
    _atomic_write_json(target, payload)
    return target


def verify_coverage_cache_binding(
    manifest_path: str | Path,
    manifest: dict[str, Any],
) -> list[str]:
    """验证 manifest 自身绑定和当前缓存内容，拒绝陈旧或被替换缓存。"""
    errors: list[str] = []
    if manifest.get("request_status") != "complete":
        return ["行情覆盖清单尚未完成实际缓存绑定"]
    binding = manifest.get("cache_binding")
    if not isinstance(binding, dict):
        return ["行情覆盖清单缺少 cache_binding"]
    expected_hash = binding.get("binding_sha256")
    unsigned = {
        key: value for key, value in binding.items()
        if key != "binding_sha256"
    }
    if expected_hash != _canonical_sha256(unsigned):
        errors.append("行情覆盖清单 cache_binding 自身哈希不匹配")
    cache_file = str(binding.get("cache_file", "")).strip()
    if not cache_file or Path(cache_file).name != cache_file:
        errors.append("行情覆盖清单 cache_file 必须是安全文件名")
        return errors
    cache = Path(manifest_path).resolve().parent / cache_file
    if not cache.is_file():
        errors.append(f"行情覆盖清单绑定的缓存不存在: {cache}")
        return errors
    if int(binding.get("cache_size_bytes", -1)) != cache.stat().st_size:
        errors.append("行情覆盖清单绑定的缓存大小已变化")
    if str(binding.get("cache_sha256", "")) != _sha256_file(cache):
        errors.append("行情覆盖清单绑定的缓存 SHA-256 已变化")
    if float(binding.get("price_source_lineage_ratio", 0.0)) < 1.0:
        errors.append("行情覆盖清单记录的来源血缘不完整")
    if float(binding.get("status_source_lineage_ratio", 0.0)) < 1.0:
        errors.append("行情覆盖清单记录的状态来源血缘不完整")
    bound_columns = binding.get("cache_columns")
    required = {
        "date",
        "code",
        "is_st",
        "is_suspended",
        "price_source",
        "status_source",
    }
    if not isinstance(bound_columns, list) or not required.issubset(
        set(map(str, bound_columns or []))
    ):
        errors.append("行情覆盖清单绑定的缓存列契约不完整")
    return errors


def load_bound_point_in_time_membership(
    manifest_path: str | Path,
    manifest: dict[str, Any],
) -> tuple[pd.DataFrame | None, list[str]]:
    """从 manifest 的哈希绑定加载 PIT membership；不接受静态降级。"""
    if manifest.get("membership_mode") != "point_in_time":
        return None, ["行情覆盖清单没有 point_in_time 成分证据"]
    binding = manifest.get("membership_binding")
    if not isinstance(binding, dict):
        return None, ["行情覆盖清单缺少 membership_binding"]
    unsigned = {
        key: value for key, value in binding.items()
        if key != "binding_sha256"
    }
    if binding.get("binding_sha256") != _canonical_sha256(unsigned):
        return None, ["行情覆盖清单 membership_binding 自身哈希不匹配"]
    panel_name = str(binding.get("panel_file", ""))
    receipt_name = str(binding.get("receipt_file", ""))
    if (
        Path(panel_name).name != panel_name
        or Path(receipt_name).name != receipt_name
        or not panel_name
        or not receipt_name
    ):
        return None, ["行情覆盖清单 membership 文件名不安全"]
    base = Path(manifest_path).resolve().parent
    panel_path = base / panel_name
    receipt_path = base / receipt_name
    errors: list[str] = []
    if not panel_path.is_file() or _sha256_file(panel_path) != binding.get(
        "panel_sha256"
    ):
        errors.append("PIT membership panel 缺失或 SHA-256 已变化")
    if not receipt_path.is_file() or _sha256_file(receipt_path) != binding.get(
        "receipt_sha256"
    ):
        errors.append("PIT membership receipt 缺失或 SHA-256 已变化")
    if errors:
        return None, errors
    try:
        from .membership import (
            load_membership_evidence,
            membership_union_codes,
        )

        panel, receipt = load_membership_evidence(
            panel_path,
            receipt_path=receipt_path,
            expected_universe=str(manifest["universe"]),
            expected_provider=str(binding["provider"]),
        )
    except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
        return None, [f"PIT membership 证据无效: {exc}"]
    if receipt.get("evidence_sha256") != binding.get(
        "membership_evidence_sha256"
    ):
        errors.append("PIT membership evidence SHA-256 与 manifest 不一致")
    sessions = _normalise_sessions(panel["date"].unique())
    expected_sessions = _expected_sessions_from_manifest(manifest)
    if not sessions.equals(expected_sessions):
        errors.append("PIT membership 交易日与 coverage 请求区间不一致")
    if membership_union_codes(panel) != sorted(manifest["expected_codes"]):
        errors.append("PIT membership 历史并集与 expected_codes 不一致")
    return (panel if not errors else None), errors


def audit_coverage_cache(
    cache_path: str | Path,
    *,
    manifest_path: str | Path | None = None,
) -> dict[str, Any]:
    """只读审计缓存可追溯性；不根据目录名自动补来源。"""
    cache = Path(cache_path)
    manifest_file = (
        Path(manifest_path)
        if manifest_path is not None
        else coverage_manifest_path(cache)
    )
    issues: list[str] = []
    if not cache.is_file():
        evidence: dict[str, Any] = {
            "schema_version": COVERAGE_CACHE_AUDIT_SCHEMA_VERSION,
            "cache_path": str(cache.resolve()),
            "cache_exists": False,
            "manifest_path": str(manifest_file.resolve()),
            "manifest_status": None,
            "finalization_eligible": False,
            "trusted_for_research": False,
            "issues": ["cache_missing"],
            "auto_repair": False,
        }
        evidence["evidence_sha256"] = _canonical_sha256(evidence)
        return evidence
    try:
        import pyarrow.parquet as parquet

        parquet_file = parquet.ParquetFile(cache)
    except (ImportError, OSError, ValueError) as exc:
        raise ValueError(f"无法读取 coverage Parquet: {exc}") from exc

    columns = list(parquet_file.schema.names)
    required = {
        "date",
        "code",
        "is_st",
        "is_suspended",
        "price_source",
        "status_source",
    }
    missing = sorted(required - set(columns))
    if missing:
        issues.append("cache_missing_columns:" + ",".join(missing))

    source_counts: dict[str, int] = {}
    status_source_counts: dict[str, int] = {}
    observed_codes: set[str] = set()
    lineage_rows = 0
    status_lineage_rows = 0
    total_rows = int(parquet_file.metadata.num_rows)
    if "code" in columns:
        for batch in parquet_file.iter_batches(
            columns=["code"],
            batch_size=500_000,
        ):
            values = batch.column(0).to_pandas().dropna().astype(str)
            observed_codes.update(
                normalize_stock_code(value) for value in values.unique()
            )
    if "price_source" in columns:
        for batch in parquet_file.iter_batches(
            columns=["price_source"],
            batch_size=500_000,
        ):
            values = (
                batch.column(0)
                .to_pandas()
                .fillna("")
                .astype(str)
                .str.strip()
            )
            lineage_rows += int(values.ne("").sum())
            for name, count in values[values.ne("")].value_counts().items():
                source_counts[str(name)] = (
                    source_counts.get(str(name), 0) + int(count)
                )
    if "status_source" in columns:
        for batch in parquet_file.iter_batches(
            columns=["status_source"],
            batch_size=500_000,
        ):
            values = (
                batch.column(0)
                .to_pandas()
                .fillna("")
                .astype(str)
                .str.strip()
            )
            status_lineage_rows += int(values.ne("").sum())
            for name, count in values[values.ne("")].value_counts().items():
                status_source_counts[str(name)] = (
                    status_source_counts.get(str(name), 0) + int(count)
                )
    lineage_ratio = (
        float(lineage_rows / total_rows) if total_rows else 0.0
    )
    if lineage_ratio < 1.0:
        issues.append(
            f"cache_source_lineage_incomplete:{lineage_ratio:.12f}"
        )
    status_lineage_ratio = (
        float(status_lineage_rows / total_rows) if total_rows else 0.0
    )
    if status_lineage_ratio < 1.0:
        issues.append(
            "cache_status_lineage_incomplete:"
            f"{status_lineage_ratio:.12f}"
        )

    manifest: dict[str, Any] | None = None
    manifest_errors: list[str] = []
    if manifest_file.is_file():
        try:
            manifest = load_coverage_manifest(manifest_file)
        except ValueError as exc:
            manifest_errors.append(f"manifest_invalid:{exc}")
        else:
            if manifest.get("request_status") == "complete":
                manifest_errors.extend(
                    verify_coverage_cache_binding(manifest_file, manifest)
                )
            else:
                manifest_errors.append("manifest_cache_binding_incomplete")
    else:
        manifest_errors.append("manifest_missing")

    declared = {
        str(value).strip()
        for value in (manifest or {}).get("sources", [])
        if str(value).strip()
    }
    unexpected = sorted(set(source_counts) - declared) if declared else []
    if unexpected:
        issues.append("cache_has_undeclared_sources:" + ",".join(unexpected))
    unexpected_status_sources = (
        sorted(set(status_source_counts) - declared) if declared else []
    )
    if unexpected_status_sources:
        issues.append(
            "cache_has_undeclared_status_sources:"
            + ",".join(unexpected_status_sources)
        )

    expected_codes = set((manifest or {}).get("expected_codes", []))
    missing_expected_codes = sorted(expected_codes - observed_codes)
    unexpected_codes = sorted(observed_codes - expected_codes)
    if expected_codes and missing_expected_codes:
        issues.append(
            "cache_missing_expected_codes:"
            f"{len(missing_expected_codes)}:"
            + ",".join(missing_expected_codes[:20])
        )
    if expected_codes and unexpected_codes:
        issues.append(
            "cache_has_unexpected_codes:"
            f"{len(unexpected_codes)}:"
            + ",".join(unexpected_codes[:20])
        )

    evidence: dict[str, Any] = {
        "schema_version": COVERAGE_CACHE_AUDIT_SCHEMA_VERSION,
        "cache_path": str(cache.resolve()),
        "cache_exists": True,
        "cache_sha256": _sha256_file(cache),
        "cache_size_bytes": int(cache.stat().st_size),
        "cache_row_count": total_rows,
        "cache_columns": columns,
        "observed_code_count": len(observed_codes),
        "missing_expected_code_count": len(missing_expected_codes),
        "unexpected_code_count": len(unexpected_codes),
        "price_source_lineage_ratio": lineage_ratio,
        "status_source_lineage_ratio": status_lineage_ratio,
        "source_counts": dict(sorted(source_counts.items())),
        "status_source_counts": dict(sorted(status_source_counts.items())),
        "manifest_path": str(manifest_file.resolve()),
        "manifest_status": (
            manifest.get("request_status") if manifest is not None else None
        ),
        "finalization_eligible": not issues,
        "trusted_for_research": not issues and not manifest_errors,
        "issues": [*issues, *manifest_errors],
        "auto_repair": False,
    }
    evidence["evidence_sha256"] = _canonical_sha256(evidence)
    return evidence


def load_coverage_manifest(path: str | Path) -> dict[str, Any]:
    """读取并校验行情覆盖清单。"""
    target = Path(path)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except json.JSONDecodeError as exc:
        raise ValueError(f"行情覆盖清单不是有效 JSON: {target}") from exc
    if not isinstance(payload, dict):
        raise ValueError("行情覆盖清单必须是 JSON object")
    if payload.get("schema_version") != COVERAGE_MANIFEST_SCHEMA_VERSION:
        raise ValueError(
            "不支持的行情覆盖清单版本: "
            f"{payload.get('schema_version')!r}"
        )
    codes = payload.get("expected_codes")
    if not isinstance(codes, list) or not codes:
        raise ValueError("行情覆盖清单 expected_codes 缺失或为空")
    for key in ("requested_start", "requested_end"):
        if not str(payload.get(key, "")).strip():
            raise ValueError(f"行情覆盖清单缺少 {key}")
    return payload


@dataclass(frozen=True)
class CoveragePolicy:
    """研究行情覆盖门禁阈值。"""

    min_global_ratio: float = 0.98
    min_session_ratio: float = 0.90
    min_code_ratio: float = 0.90
    require_source_lineage: bool = True
    max_gap_examples: int = 20

    def __post_init__(self) -> None:
        for name in (
            "min_global_ratio",
            "min_session_ratio",
            "min_code_ratio",
        ):
            value = float(getattr(self, name))
            if not 0 < value <= 1:
                raise ValueError(f"{name} 必须在 (0, 1] 内")
        if self.max_gap_examples <= 0:
            raise ValueError("max_gap_examples 必须为正整数")


@dataclass
class DataCoverageReport:
    """可机读的研究行情覆盖评估结果。"""

    passed: bool
    expected_code_count: int
    observed_code_count: int
    expected_session_count: int
    observed_session_count: int
    expected_cell_count: int
    observed_cell_count: int
    global_ratio: float
    worst_session_ratio: float
    worst_code_ratio: float
    source_lineage_ratio: float
    explicit_suspension_rows: int
    missing_codes: list[str] = field(default_factory=list)
    missing_sessions: list[str] = field(default_factory=list)
    unexplained_gap_count: int = 0
    gap_examples: list[dict[str, str]] = field(default_factory=list)
    unverified_prefix_codes: list[str] = field(default_factory=list)
    source_counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    manifest_path: str = ""
    manifest: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def write(self, path: str | Path) -> Path:
        target = Path(path)
        _atomic_write_json(target, self.to_dict())
        return target


def _normalise_sessions(values: Iterable[Any]) -> pd.DatetimeIndex:
    sessions = pd.DatetimeIndex(pd.to_datetime(list(values))).normalize()
    if sessions.tz is not None:
        sessions = sessions.tz_localize(None)
    return sessions.drop_duplicates().sort_values()


def _expected_sessions_from_manifest(
    manifest: dict[str, Any],
) -> pd.DatetimeIndex:
    start = pd.Timestamp(manifest["requested_start"]).normalize()
    end = latest_trading_day(manifest["requested_end"]).normalize()
    if end < start:
        raise ValueError("行情覆盖清单 requested_end 早于 requested_start")
    return _normalise_sessions(trading_days_between(str(start.date()), str(end.date())))


def assess_price_coverage(
    prices: pd.DataFrame,
    *,
    expected_codes: Iterable[str],
    expected_sessions: Iterable[Any],
    expected_membership: pd.DataFrame | None = None,
    policy: CoveragePolicy | None = None,
    manifest_path: str = "",
    manifest: dict[str, Any] | None = None,
) -> DataCoverageReport:
    """按权威股票池和交易日矩阵评估研究行情覆盖。

    每只股票从首次观察日开始进入预期矩阵，此前区间列为
    ``unverified_prefix_codes``，避免把尚未上市的日期误报为行情缺失。
    股票一旦出现，此后至研究结束日都必须满足覆盖阈值；中途或尾部
    消失会被识别。整只股票从未出现则直接失败。

    停牌必须有显式 ``is_suspended=True`` 行才算已解释；完全缺行不会被
    猜测为停牌。
    """
    policy = policy or CoveragePolicy()
    errors: list[str] = []
    required = {"date", "code", "is_suspended"}
    missing_columns = sorted(required - set(prices.columns))
    if missing_columns:
        errors.append(f"覆盖门禁缺少行情列: {', '.join(missing_columns)}")
        return DataCoverageReport(
            passed=False,
            expected_code_count=0,
            observed_code_count=0,
            expected_session_count=0,
            observed_session_count=0,
            expected_cell_count=0,
            observed_cell_count=0,
            global_ratio=0.0,
            worst_session_ratio=0.0,
            worst_code_ratio=0.0,
            source_lineage_ratio=0.0,
            explicit_suspension_rows=0,
            errors=errors,
            manifest_path=manifest_path,
            manifest=manifest or {},
        )

    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce").dt.normalize()
    frame["code"] = frame["code"].astype(str).map(normalize_stock_code)
    duplicate_mask = frame.duplicated(["date", "code"], keep=False)
    if duplicate_mask.any():
        errors.append(
            "覆盖门禁检测到重复 date+code: "
            f"{int(duplicate_mask.sum())} 行"
        )
    frame = frame.dropna(subset=["date", "code"]).drop_duplicates(
        ["date", "code"], keep="last"
    )

    codes = sorted(
        {
            normalize_stock_code(str(code))
            for code in expected_codes
            if str(code).strip()
        }
    )
    sessions = _normalise_sessions(expected_sessions)
    observed_codes = sorted(set(frame["code"]))
    observed_sessions = _normalise_sessions(frame["date"].unique())
    missing_codes = sorted(set(codes) - set(observed_codes))
    if missing_codes:
        errors.append(
            f"权威股票池有 {len(missing_codes)} 只完全没有行情"
        )

    observed_pairs = set(zip(frame["date"], frame["code"]))
    first_seen = frame.groupby("code")["date"].min().to_dict()
    expected_pairs: list[tuple[pd.Timestamp, str]] = []
    unverified_prefix_codes: list[str] = []
    if expected_membership is not None:
        membership = expected_membership[["date", "code"]].copy()
        membership["date"] = pd.to_datetime(
            membership["date"], errors="coerce"
        ).dt.normalize()
        membership["code"] = (
            membership["code"].astype(str).map(normalize_stock_code)
        )
        if membership.isna().any().any():
            errors.append("PIT membership 含无效 date/code")
        if membership.duplicated(["date", "code"]).any():
            errors.append("PIT membership 存在重复 date+code")
        membership = membership.dropna().drop_duplicates()
        unexpected_membership_codes = sorted(
            set(membership["code"]) - set(codes)
        )
        if unexpected_membership_codes:
            errors.append("PIT membership 含 expected_codes 外代码")
        expected_pairs = sorted(
            set(zip(membership["date"], membership["code"]))
        )
    else:
        for code in codes:
            start = first_seen.get(code)
            if start is None:
                continue
            if len(sessions) and pd.Timestamp(start) > sessions[0]:
                unverified_prefix_codes.append(code)
            expected_pairs.extend(
                (session, code)
                for session in sessions
                if session >= pd.Timestamp(start)
            )

    active_by_session: dict[pd.Timestamp, list[str]] = {}
    active_by_code: dict[str, list[pd.Timestamp]] = {}
    for session, code in expected_pairs:
        active_by_session.setdefault(session, []).append(code)
        active_by_code.setdefault(code, []).append(session)

    active_sessions = {session for session, _ in expected_pairs}
    observed_session_set = set(observed_sessions)
    missing_sessions = [
        session.strftime("%Y-%m-%d")
        for session in sessions
        if session in active_sessions and session not in observed_session_set
    ]
    if missing_sessions:
        errors.append(
            f"研究区间有 {len(missing_sessions)} 个交易日完全没有行情"
        )

    missing_pairs = [pair for pair in expected_pairs if pair not in observed_pairs]
    expected_cell_count = len(expected_pairs)
    observed_cell_count = expected_cell_count - len(missing_pairs)
    global_ratio = (
        observed_cell_count / expected_cell_count if expected_cell_count else 0.0
    )

    session_ratios: list[float] = []
    for session in sessions:
        active = active_by_session.get(session, [])
        if not active:
            continue
        present = sum((session, code) in observed_pairs for code in active)
        session_ratios.append(present / len(active))
    worst_session_ratio = min(session_ratios) if session_ratios else 0.0

    code_ratios: list[float] = []
    for code in codes:
        active_sessions = active_by_code.get(code, [])
        if not active_sessions:
            continue
        present = sum((session, code) in observed_pairs for session in active_sessions)
        code_ratios.append(present / len(active_sessions))
    worst_code_ratio = min(code_ratios) if code_ratios else 0.0

    source_counts: dict[str, int] = {}
    if "price_source" in frame.columns:
        source = frame["price_source"].fillna("").astype(str).str.strip()
        source_counts = {
            str(name): int(count)
            for name, count in source[source.ne("")].value_counts().items()
        }
        source_lineage_ratio = float(source.ne("").mean()) if len(source) else 0.0
    else:
        source_lineage_ratio = 0.0

    if global_ratio < policy.min_global_ratio:
        errors.append(
            "全局行情覆盖率不足: "
            f"{global_ratio:.2%} < {policy.min_global_ratio:.2%}"
        )
    if worst_session_ratio < policy.min_session_ratio:
        errors.append(
            "最差交易日截面覆盖率不足: "
            f"{worst_session_ratio:.2%} < {policy.min_session_ratio:.2%}"
        )
    if worst_code_ratio < policy.min_code_ratio:
        errors.append(
            "最差股票时间覆盖率不足: "
            f"{worst_code_ratio:.2%} < {policy.min_code_ratio:.2%}"
        )
    if policy.require_source_lineage and source_lineage_ratio < 1.0:
        errors.append(
            "行情来源血缘不完整: "
            f"{source_lineage_ratio:.2%}，要求 100.00%"
        )

    gap_examples = [
        {"date": session.strftime("%Y-%m-%d"), "code": code}
        for session, code in missing_pairs[: policy.max_gap_examples]
    ]
    explicit_suspension_rows = int(
        frame["is_suspended"].fillna(False).astype(bool).sum()
    )
    return DataCoverageReport(
        passed=not errors,
        expected_code_count=len(codes),
        observed_code_count=len(set(codes) & set(observed_codes)),
        expected_session_count=len(sessions),
        observed_session_count=len(set(sessions) & set(observed_sessions)),
        expected_cell_count=expected_cell_count,
        observed_cell_count=observed_cell_count,
        global_ratio=float(global_ratio),
        worst_session_ratio=float(worst_session_ratio),
        worst_code_ratio=float(worst_code_ratio),
        source_lineage_ratio=float(source_lineage_ratio),
        explicit_suspension_rows=explicit_suspension_rows,
        missing_codes=missing_codes,
        missing_sessions=missing_sessions,
        unexplained_gap_count=len(missing_pairs),
        gap_examples=gap_examples,
        unverified_prefix_codes=sorted(unverified_prefix_codes),
        source_counts=source_counts,
        errors=errors,
        manifest_path=manifest_path,
        manifest=manifest or {},
    )


def assess_configured_price_coverage(
    prices: pd.DataFrame,
    *,
    coverage_config: dict[str, Any],
    default_manifest_path: str | Path,
) -> DataCoverageReport:
    """依据 experiment.data.coverage 构造并执行研究覆盖门禁。"""
    configured_path = coverage_config.get("manifest_path")
    path = Path(configured_path) if configured_path else Path(default_manifest_path)
    try:
        manifest = load_coverage_manifest(path)
    except (FileNotFoundError, ValueError) as exc:
        if coverage_config.get("manifest_required", True):
            return DataCoverageReport(
                passed=False,
                expected_code_count=0,
                observed_code_count=int(prices["code"].nunique())
                if "code" in prices
                else 0,
                expected_session_count=0,
                observed_session_count=int(
                    pd.to_datetime(prices["date"]).dt.normalize().nunique()
                )
                if "date" in prices
                else 0,
                expected_cell_count=0,
                observed_cell_count=0,
                global_ratio=0.0,
                worst_session_ratio=0.0,
                worst_code_ratio=0.0,
                source_lineage_ratio=0.0,
                explicit_suspension_rows=0,
                errors=[f"缺少有效的权威行情覆盖清单 {path}: {exc}"],
                manifest_path=str(path),
            )
        raise

    membership: pd.DataFrame | None = None
    membership_errors: list[str] = []
    if (
        coverage_config.get("require_point_in_time_membership", False)
        or manifest.get("membership_mode") == "point_in_time"
    ):
        membership, membership_errors = load_bound_point_in_time_membership(
            path,
            manifest,
        )

    policy = CoveragePolicy(
        min_global_ratio=float(coverage_config.get("min_global_ratio", 0.98)),
        min_session_ratio=float(coverage_config.get("min_session_ratio", 0.90)),
        min_code_ratio=float(coverage_config.get("min_code_ratio", 0.90)),
        require_source_lineage=bool(
            coverage_config.get("require_source_lineage", True)
        ),
        max_gap_examples=int(coverage_config.get("max_gap_examples", 20)),
    )
    report = assess_price_coverage(
        prices,
        expected_codes=manifest["expected_codes"],
        expected_sessions=_expected_sessions_from_manifest(manifest),
        expected_membership=membership,
        policy=policy,
        manifest_path=str(path),
        manifest=manifest,
    )
    if coverage_config.get("require_cache_binding", False):
        report.errors.extend(
            verify_coverage_cache_binding(path, manifest)
        )
        report.errors = list(dict.fromkeys(report.errors))
        report.passed = not report.errors
    if membership_errors:
        report.errors.extend(membership_errors)
        report.errors = list(dict.fromkeys(report.errors))
        report.passed = False
    return report
