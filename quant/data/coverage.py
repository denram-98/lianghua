"""研究行情覆盖契约：权威股票池、交易日矩阵、来源血缘与 fail-closed。"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from .calendar import latest_trading_day, trading_days_between
from .codes import normalize_stock_code


COVERAGE_MANIFEST_SCHEMA_VERSION = 1
PRICE_LINEAGE_COLUMNS = ("price_source", "fallback_sources")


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
    }
    _atomic_write_json(target, payload)
    return target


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
    for code in codes:
        start = first_seen.get(code)
        if start is None:
            continue
        if len(sessions) and pd.Timestamp(start) > sessions[0]:
            unverified_prefix_codes.append(code)
        expected_pairs.extend(
            (session, code) for session in sessions if session >= pd.Timestamp(start)
        )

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
        active = [
            code
            for code in codes
            if code in first_seen and pd.Timestamp(first_seen[code]) <= session
        ]
        if not active:
            continue
        present = sum((session, code) in observed_pairs for code in active)
        session_ratios.append(present / len(active))
    worst_session_ratio = min(session_ratios) if session_ratios else 0.0

    code_ratios: list[float] = []
    for code in codes:
        if code not in first_seen:
            continue
        active_sessions = [
            session for session in sessions if session >= pd.Timestamp(first_seen[code])
        ]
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

    policy = CoveragePolicy(
        min_global_ratio=float(coverage_config.get("min_global_ratio", 0.98)),
        min_session_ratio=float(coverage_config.get("min_session_ratio", 0.90)),
        min_code_ratio=float(coverage_config.get("min_code_ratio", 0.90)),
        require_source_lineage=bool(
            coverage_config.get("require_source_lineage", True)
        ),
        max_gap_examples=int(coverage_config.get("max_gap_examples", 20)),
    )
    return assess_price_coverage(
        prices,
        expected_codes=manifest["expected_codes"],
        expected_sessions=_expected_sessions_from_manifest(manifest),
        policy=policy,
        manifest_path=str(path),
        manifest=manifest,
    )
