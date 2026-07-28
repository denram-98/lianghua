"""固定基线之后的因子与策略衰减监控证据。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from quant.factors import FactorAdmissionRecord

from .factor_exposure import FactorInstance


DECAY_MONITOR_SCHEMA_VERSION = 1
DECAY_STATES = (
    "healthy",
    "watch",
    "decayed_candidate",
    "insufficient_data",
    "invalid",
)
_SHA256_LENGTH = 64


def _clean(value: Any) -> Any:
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    if isinstance(value, np.generic):
        return _clean(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return _clean(value)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {str(key): _clean(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _require_sha256(value: str, *, field: str) -> str:
    text = str(value)
    if len(text) != _SHA256_LENGTH or any(
        character not in "0123456789abcdef" for character in text
    ):
        raise ValueError(f"{field} 必须是 SHA-256")
    return text


def _atomic_write_text(path: Path, content: str) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_write_csv(path: Path, frame: pd.DataFrame) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    os.close(fd)
    temporary = Path(raw)
    try:
        frame.to_csv(temporary, index=False)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class DecayMonitorPolicy:
    """冻结的基线、成熟窗口和衰减分类契约。"""

    baseline_start: str
    baseline_end: str
    observation_window_days: int = 60
    min_baseline_days: int = 120
    min_observation_windows: int = 2
    min_window_coverage: float = 0.90
    warn_mean_ratio: float = 0.75
    decay_mean_ratio: float = 0.50
    warn_ir_ratio: float = 0.75
    decay_ir_ratio: float = 0.50
    warn_positive_rate_drop: float = 0.10
    decay_positive_rate_drop: float = 0.20
    min_consecutive_decay_windows: int = 2
    tolerance: float = 1e-10

    def __post_init__(self) -> None:
        start = pd.Timestamp(self.baseline_start).normalize()
        end = pd.Timestamp(self.baseline_end).normalize()
        if end < start:
            raise ValueError("baseline_end 不能早于 baseline_start")
        object.__setattr__(self, "baseline_start", start.strftime("%Y-%m-%d"))
        object.__setattr__(self, "baseline_end", end.strftime("%Y-%m-%d"))
        for field in (
            "observation_window_days",
            "min_baseline_days",
            "min_observation_windows",
            "min_consecutive_decay_windows",
        ):
            if int(getattr(self, field)) <= 0:
                raise ValueError(f"{field} 必须为正整数")
        if not 0 <= float(self.min_window_coverage) <= 1:
            raise ValueError("min_window_coverage 必须在 [0, 1] 内")
        for warning, decay in (
            ("warn_mean_ratio", "decay_mean_ratio"),
            ("warn_ir_ratio", "decay_ir_ratio"),
        ):
            warning_value = float(getattr(self, warning))
            decay_value = float(getattr(self, decay))
            if not 0 <= decay_value <= warning_value <= 1:
                raise ValueError(f"必须满足 0 <= {decay} <= {warning} <= 1")
        for warning, decay in (
            ("warn_positive_rate_drop", "decay_positive_rate_drop"),
        ):
            warning_value = float(getattr(self, warning))
            decay_value = float(getattr(self, decay))
            if not 0 <= warning_value <= decay_value <= 1:
                raise ValueError(
                    f"必须满足 0 <= {warning} <= {decay} <= 1"
                )
        if float(self.tolerance) <= 0:
            raise ValueError("tolerance 必须为正数")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FactorDecayEvidence:
    """Factor Adapter 的确切准入实例与信号/标签证据。"""

    signals: pd.DataFrame
    forward_returns: pd.DataFrame
    factor_instances: tuple[FactorInstance, ...]
    admission_records: tuple[FactorAdmissionRecord, ...]
    bench_summary: pd.DataFrame
    forward_days: int
    min_cross_section: int


@dataclass
class StrategyDecayEvidence:
    """Strategy Adapter 的固定身份与实际日收益路径。"""

    daily_returns: pd.Series
    strategy_ref: str
    strategy_sha256: str


@dataclass
class DecayMonitorResult:
    """衰减候选证据；永不自动退役因子或修改 Strategy Specification。"""

    baselines: pd.DataFrame
    windows: pd.DataFrame
    daily: pd.DataFrame
    status: pd.DataFrame
    policy: DecayMonitorPolicy
    run_id: str
    evidence_type: str
    overall_state: str
    decay_state: str
    validity_issues: tuple[str, ...]
    auto_retire: bool = False
    auto_modify_strategy: bool = False
    artifact_records: tuple[dict[str, Any], ...] = ()

    def require_valid(self) -> None:
        if self.overall_state == "invalid":
            detail = "; ".join(self.validity_issues[:5])
            raise ValueError(f"Decay Monitor 无效，拒绝继续: {detail}")

    def report(self) -> dict[str, Any]:
        policy = self.policy.to_dict()
        payload = {
            "schema_version": DECAY_MONITOR_SCHEMA_VERSION,
            "run_id": self.run_id,
            "evidence_type": self.evidence_type,
            "overall_state": self.overall_state,
            "decay_state": self.decay_state,
            "validity_issues": list(self.validity_issues),
            "auto_retire": False,
            "auto_modify_strategy": False,
            "policy": policy,
            "policy_sha256": _sha256(policy),
            "methodology": {
                "baseline": "frozen_non_overlapping_period",
                "observation": "post_baseline_mature_non_overlapping_windows",
                "factor_metric": "daily_cross_sectional_rank_ic",
                "strategy_metric": "actual_daily_return",
                "factor_window_embargo": "forward_days",
                "partial_tail_used": False,
                "automatic_retirement": False,
            },
            "artifact_records": list(self.artifact_records),
            "baselines": _records(self.baselines),
            "windows": _records(self.windows),
            "status": _records(self.status),
        }
        payload["report_sha256"] = _sha256(payload)
        return payload

    def _markdown(self) -> str:
        lines = [
            "# Decay Monitor",
            "",
            f"- Run ID: `{self.run_id}`",
            f"- 证据类型: `{self.evidence_type}`",
            f"- 证据状态: `{self.overall_state}`",
            f"- 衰减状态: `{self.decay_state}`",
            "- 自动退役因子: `false`",
            "- 自动修改 Strategy Specification: `false`",
            "",
            "## 状态",
            "",
            "| 对象 | 状态 | 基线均值 | 最新均值比 | 连续衰减窗口 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        for row in self.status.itertuples(index=False):
            ratio = (
                "NA"
                if pd.isna(row.latest_mean_ratio)
                else f"{row.latest_mean_ratio:.4f}"
            )
            lines.append(
                f"| {row.subject_ref} | {row.state} | "
                f"{row.baseline_mean:.6f} | {ratio} | "
                f"{row.consecutive_decay_windows} |"
            )
        if self.validity_issues:
            lines.extend(
                [
                    "",
                    "## 证据问题",
                    "",
                    *[f"- `{issue}`" for issue in self.validity_issues],
                ]
            )
        return "\n".join(lines).rstrip() + "\n"

    def write(self, output_dir: str | Path) -> list[Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        baseline_path = target / "decay_monitor_baselines.csv"
        windows_path = target / "decay_monitor_windows.csv"
        daily_path = target / "decay_monitor_daily.csv"
        status_path = target / "decay_monitor_status.csv"
        report_path = target / "decay_monitor_report.json"
        markdown_path = target / "decay_monitor.md"
        for path, frame in (
            (baseline_path, self.baselines),
            (windows_path, self.windows),
            (daily_path, self.daily),
            (status_path, self.status),
        ):
            _atomic_write_csv(path, frame)
        _atomic_write_text(markdown_path, self._markdown())
        records = []
        for path in (
            baseline_path,
            windows_path,
            daily_path,
            status_path,
            markdown_path,
        ):
            records.append(
                {
                    "name": path.name,
                    "sha256": _file_sha256(path),
                    "size_bytes": path.stat().st_size,
                }
            )
        self.artifact_records = tuple(records)
        _atomic_write_text(
            report_path,
            json.dumps(
                self.report(),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
        )
        return [
            baseline_path,
            windows_path,
            daily_path,
            status_path,
            report_path,
            markdown_path,
        ]


def _normalise_frame(
    frame: pd.DataFrame,
    *,
    label: str,
    required: set[str],
) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError(f"{label} 必须是 DataFrame")
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} 缺少列: {', '.join(missing)}")
    result = frame.copy(deep=True)
    result["date"] = pd.to_datetime(
        result["date"], errors="raise"
    ).dt.normalize()
    result["code"] = result["code"].astype(str)
    duplicated = result.duplicated(["date", "code"], keep=False)
    if duplicated.any():
        raise ValueError(
            f"{label} 存在重复 date+code: {int(duplicated.sum())} 行"
        )
    return result.sort_values(["date", "code"]).reset_index(drop=True)


def _normalise_strategy_returns(values: pd.Series) -> pd.Series:
    if not isinstance(values, pd.Series):
        raise TypeError("daily_returns 必须是 Series")
    result = values.copy(deep=True)
    dates = pd.DatetimeIndex(
        pd.to_datetime(result.index, errors="raise")
    ).normalize()
    if dates.duplicated().any():
        raise ValueError("daily_returns 日期归一化后重复")
    result.index = dates
    result = pd.to_numeric(result, errors="raise").astype(float)
    if not np.isfinite(result.to_numpy(dtype=float)).all():
        raise ValueError("daily_returns 不能包含 NaN 或无穷值")
    if (result <= -1.0).any():
        raise ValueError("daily_returns 不能小于等于 -100%")
    return result.sort_index()


def _rank_ic(values: pd.DataFrame, factor: str) -> float:
    valid = values[[factor, "forward_return"]].dropna()
    x = valid[factor].rank(method="average").to_numpy(dtype=float, copy=True)
    y = (
        valid["forward_return"]
        .rank(method="average")
        .to_numpy(dtype=float, copy=True)
    )
    x -= x.mean()
    y -= y.mean()
    denominator = float(np.linalg.norm(x) * np.linalg.norm(y))
    if denominator <= 1e-12:
        return float("nan")
    return float(np.dot(x, y) / denominator)


def _stats(values: pd.Series) -> dict[str, float | int]:
    series = pd.to_numeric(values, errors="coerce").dropna().astype(float)
    if series.empty:
        return {
            "n_days": 0,
            "mean": np.nan,
            "std": np.nan,
            "ir": np.nan,
            "positive_rate": np.nan,
        }
    mean = float(series.mean())
    std = float(series.std())
    if pd.isna(std):
        ir = np.nan
    elif std <= 1e-12:
        ir = 999.0 if mean > 0 else -999.0 if mean < 0 else 0.0
    else:
        ir = mean / std
    return {
        "n_days": int(len(series)),
        "mean": mean,
        "std": std,
        "ir": float(ir),
        "positive_rate": float((series > 0).mean()),
    }


def _factor_adapter(
    evidence: FactorDecayEvidence,
    *,
    policy: DecayMonitorPolicy,
    run_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    if int(evidence.forward_days) <= 0:
        raise ValueError("forward_days 必须为正整数")
    if int(evidence.min_cross_section) < 3:
        raise ValueError("min_cross_section 至少为 3")
    instances = tuple(evidence.factor_instances)
    admissions = tuple(evidence.admission_records)
    if not instances:
        raise ValueError("factor_instances 不能为空")
    if any(not isinstance(item, FactorInstance) for item in instances):
        raise TypeError("factor_instances 只能包含 FactorInstance")
    if any(not isinstance(item, FactorAdmissionRecord) for item in admissions):
        raise TypeError("admission_records 只能包含 FactorAdmissionRecord")
    aliases = [item.output_column for item in instances]
    refs = [item.instance_id for item in instances]
    if len(aliases) != len(set(aliases)) or len(refs) != len(set(refs)):
        raise ValueError("factor_instances 身份和输出别名必须唯一")
    admission_by_alias = {
        item.output_column: item for item in admissions
    }
    if len(admission_by_alias) != len(admissions):
        raise ValueError("admission_records output_column 必须唯一")
    signals = _normalise_frame(
        evidence.signals,
        label="signals",
        required={"date", "code", *aliases},
    )
    returns = _normalise_frame(
        evidence.forward_returns,
        label="forward_returns",
        required={"date", "code", "forward_return"},
    )
    returns["forward_return"] = pd.to_numeric(
        returns["forward_return"], errors="coerce"
    )
    summary = evidence.bench_summary.copy(deep=True)
    required_summary = {
        "factor",
        "state",
        "oos_start",
        "oos_end",
        "oos_days",
        "oos_ic_mean",
        "oos_ic_std",
        "oos_ic_ir",
    }
    missing_summary = sorted(required_summary - set(summary.columns))
    if missing_summary:
        raise ValueError(
            "bench_summary 缺少列: " + ", ".join(missing_summary)
        )
    summary["factor"] = summary["factor"].astype(str)
    if summary["factor"].duplicated().any():
        raise ValueError("bench_summary factor 必须唯一")
    summary_by_alias = summary.set_index("factor")
    daily_rows: list[dict[str, Any]] = []
    subject_specs: list[dict[str, Any]] = []
    issues: list[str] = []
    merged_base = returns.merge(
        signals[["date", "code", *aliases]],
        on=["date", "code"],
        how="left",
        validate="one_to_one",
    )
    for instance in instances:
        alias = instance.output_column
        if alias not in admission_by_alias:
            raise ValueError(f"缺少因子准入身份: {alias}")
        admission = admission_by_alias[alias]
        if (
            admission.factor_ref != instance.factor_ref
            or admission.parameters_sha256 != instance.parameters_sha256
        ):
            issues.append(f"factor_admission_identity_mismatch:{alias}")
        if admission.state != "admitted":
            issues.append(f"factor_baseline_not_admitted:{alias}")
        if alias not in summary_by_alias.index:
            raise ValueError(f"bench_summary 缺少正式因子: {alias}")
        bench_row = summary_by_alias.loc[alias]
        if str(bench_row["state"]) != "admitted":
            issues.append(f"factor_baseline_not_admitted:{alias}")
        if (
            pd.Timestamp(bench_row["oos_start"]).normalize()
            != pd.Timestamp(policy.baseline_start)
            or pd.Timestamp(bench_row["oos_end"]).normalize()
            != pd.Timestamp(policy.baseline_end)
        ):
            issues.append(f"bench_baseline_period_mismatch:{alias}")
        frame = merged_base[["date", "code", "forward_return", alias]].copy()
        frame[alias] = pd.to_numeric(frame[alias], errors="coerce")
        for date, cross_section in frame.groupby("date", sort=True):
            authoritative = cross_section[
                cross_section["forward_return"].notna()
            ]
            complete = authoritative[[alias, "forward_return"]].notna().all(
                axis=1
            )
            n_authoritative = int(len(authoritative))
            n_pairs = int(complete.sum())
            coverage = (
                float(n_pairs / n_authoritative) if n_authoritative else 0.0
            )
            metric = (
                _rank_ic(authoritative, alias)
                if n_pairs >= int(evidence.min_cross_section)
                else np.nan
            )
            row = {
                "schema_version": DECAY_MONITOR_SCHEMA_VERSION,
                "run_id": run_id,
                "evidence_type": "factor",
                "subject_alias": alias,
                "subject_ref": instance.instance_id,
                "date": pd.Timestamp(date),
                "metric_name": "rank_ic",
                "metric_value": metric,
                "n_observations": n_pairs,
                "cross_section_coverage": coverage,
                "period": "unassigned",
                "window_id": 0,
            }
            daily_rows.append(row)
        subject_specs.append(
            {
                "subject_alias": alias,
                "subject_ref": instance.instance_id,
                "metric_name": "rank_ic",
                "source_run_id": admission.bench_run_id,
                "source_report_sha256": admission.report_sha256,
                "source_policy_sha256": admission.policy_sha256,
                "bench_row": bench_row.to_dict(),
                "embargo_days": int(evidence.forward_days),
            }
        )
    return daily_rows, subject_specs, list(dict.fromkeys(issues))


def _strategy_adapter(
    evidence: StrategyDecayEvidence,
    *,
    run_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    strategy_ref = str(evidence.strategy_ref).strip()
    if not strategy_ref:
        raise ValueError("strategy_ref 不能为空")
    strategy_sha256 = _require_sha256(
        evidence.strategy_sha256, field="strategy_sha256"
    )
    returns = _normalise_strategy_returns(evidence.daily_returns)
    subject_ref = f"{strategy_ref}#{strategy_sha256}"
    rows = []
    for date, value in returns.items():
        rows.append(
            {
                "schema_version": DECAY_MONITOR_SCHEMA_VERSION,
                "run_id": run_id,
                "evidence_type": "strategy",
                "subject_alias": strategy_ref,
                "subject_ref": subject_ref,
                "date": pd.Timestamp(date),
                "metric_name": "daily_return",
                "metric_value": float(value),
                "n_observations": 1,
                "cross_section_coverage": 1.0,
                "period": "unassigned",
                "window_id": 0,
            }
        )
    specs = [
        {
            "subject_alias": strategy_ref,
            "subject_ref": subject_ref,
            "metric_name": "daily_return",
            "source_run_id": run_id,
            "source_report_sha256": strategy_sha256,
            "source_policy_sha256": strategy_sha256,
            "bench_row": None,
            "embargo_days": 0,
        }
    ]
    return rows, specs, []


def _classify_window(
    *,
    mean_ratio: float,
    ir_ratio: float,
    positive_rate_drop: float,
    coverage: float,
    policy: DecayMonitorPolicy,
) -> tuple[str, str]:
    if coverage < policy.min_window_coverage:
        return "invalid", "min_window_coverage"
    decayed = (
        mean_ratio <= policy.decay_mean_ratio
        and (
            ir_ratio <= policy.decay_ir_ratio
            or positive_rate_drop >= policy.decay_positive_rate_drop
        )
    )
    if decayed:
        return "decayed", "decay_thresholds"
    watch = (
        mean_ratio <= policy.warn_mean_ratio
        or ir_ratio <= policy.warn_ir_ratio
        or positive_rate_drop >= policy.warn_positive_rate_drop
    )
    if watch:
        return "watch", "warning_thresholds"
    return "healthy", ""


def _subject_monitor(
    daily: pd.DataFrame,
    spec: dict[str, Any],
    *,
    policy: DecayMonitorPolicy,
    run_id: str,
    evidence_type: str,
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]],
    dict[str, Any],
    list[str],
    list[str],
    list[dict[str, Any]],
]:
    alias = str(spec["subject_alias"])
    subject_ref = str(spec["subject_ref"])
    frame = daily[daily["subject_ref"] == subject_ref].copy()
    frame = frame.sort_values("date").reset_index(drop=True)
    start = pd.Timestamp(policy.baseline_start)
    end = pd.Timestamp(policy.baseline_end)
    baseline_candidates = frame[frame["date"].between(start, end)]
    metric_valid = baseline_candidates[
        baseline_candidates["metric_value"].notna()
    ]
    embargo_days = int(spec["embargo_days"])
    if evidence_type == "factor" and embargo_days:
        eligible_baseline = metric_valid.iloc[:-embargo_days].copy()
        purged_indices = set(metric_valid.tail(embargo_days).index)
    else:
        eligible_baseline = metric_valid.copy()
        purged_indices = set()
    baseline_dates = set(eligible_baseline["date"])
    purged_dates = set(metric_valid.loc[list(purged_indices), "date"])
    frame.loc[frame["date"].isin(baseline_dates), "period"] = "baseline"
    frame.loc[frame["date"].isin(purged_dates), "period"] = "baseline_purged"
    baseline_stats = _stats(eligible_baseline["metric_value"])
    invalid: list[str] = []
    insufficient: list[str] = []
    bench_row = spec.get("bench_row")
    if bench_row is not None:
        comparisons = {
            "oos_days": ("n_days", int),
            "oos_ic_mean": ("mean", float),
            "oos_ic_std": ("std", float),
            "oos_ic_ir": ("ir", float),
        }
        for bench_field, (computed_field, converter) in comparisons.items():
            expected = converter(bench_row[bench_field])
            actual = converter(baseline_stats[computed_field])
            mismatch = (
                expected != actual
                if converter is int
                else not math.isclose(
                    expected,
                    actual,
                    rel_tol=0.0,
                    abs_tol=policy.tolerance,
                )
            )
            if mismatch:
                suffix = {
                    "oos_days": "days",
                    "oos_ic_mean": "mean",
                    "oos_ic_std": "std",
                    "oos_ic_ir": "ir",
                }[bench_field]
                invalid.append(f"bench_baseline_{suffix}_mismatch:{alias}")
    if int(baseline_stats["n_days"]) < policy.min_baseline_days:
        insufficient.append(f"min_baseline_days:{alias}")
    if (
        pd.isna(baseline_stats["mean"])
        or float(baseline_stats["mean"]) <= policy.tolerance
    ):
        insufficient.append(f"non_positive_baseline_mean:{alias}")

    observation = frame[frame["date"] > end]
    observation_dates = list(observation["date"].drop_duplicates())
    window_rows: list[dict[str, Any]] = []
    cursor = 0
    window_id = 1
    while cursor + policy.observation_window_days <= len(observation_dates):
        window_dates = observation_dates[
            cursor : cursor + policy.observation_window_days
        ]
        mask = frame["date"].isin(window_dates)
        frame.loc[mask, "period"] = "observation"
        frame.loc[mask, "window_id"] = window_id
        values = frame.loc[mask, "metric_value"]
        stats = _stats(values)
        coverage = float(
            int(stats["n_days"]) / policy.observation_window_days
        )
        baseline_mean = float(baseline_stats["mean"])
        baseline_ir = float(baseline_stats["ir"])
        baseline_positive = float(baseline_stats["positive_rate"])
        mean_ratio = (
            float(stats["mean"]) / baseline_mean
            if baseline_mean > policy.tolerance
            else np.nan
        )
        ir_ratio = (
            float(stats["ir"]) / baseline_ir
            if baseline_ir > policy.tolerance and pd.notna(stats["ir"])
            else np.nan
        )
        positive_drop = (
            baseline_positive - float(stats["positive_rate"])
            if pd.notna(stats["positive_rate"])
            else np.nan
        )
        state, reason = _classify_window(
            mean_ratio=mean_ratio,
            ir_ratio=ir_ratio,
            positive_rate_drop=positive_drop,
            coverage=coverage,
            policy=policy,
        )
        if state == "invalid":
            invalid.append(
                f"observation_window_coverage_below_contract:{alias}:{window_id}"
            )
        row = {
            "schema_version": DECAY_MONITOR_SCHEMA_VERSION,
            "run_id": run_id,
            "evidence_type": evidence_type,
            "subject_alias": alias,
            "subject_ref": subject_ref,
            "metric_name": spec["metric_name"],
            "window_id": window_id,
            "window_start": pd.Timestamp(window_dates[0]).strftime("%Y-%m-%d"),
            "window_end": pd.Timestamp(window_dates[-1]).strftime("%Y-%m-%d"),
            "expected_days": policy.observation_window_days,
            "n_days": int(stats["n_days"]),
            "coverage": coverage,
            "mean": float(stats["mean"]),
            "std": float(stats["std"]),
            "ir": float(stats["ir"]),
            "positive_rate": float(stats["positive_rate"]),
            "mean_ratio": mean_ratio,
            "ir_ratio": ir_ratio,
            "positive_rate_drop": positive_drop,
            "state": state,
            "reason": reason,
        }
        row["window_sha256"] = _sha256(row)
        window_rows.append(row)
        cursor += policy.observation_window_days
        embargo = observation_dates[cursor : cursor + embargo_days]
        if embargo:
            embargo_mask = frame["date"].isin(embargo)
            frame.loc[embargo_mask, "period"] = "observation_embargo"
        cursor += embargo_days
        window_id += 1
    tail_dates = observation_dates[cursor:]
    if tail_dates:
        frame.loc[frame["date"].isin(tail_dates), "period"] = "observation_tail"
    if len(window_rows) < policy.min_observation_windows:
        insufficient.append(f"min_observation_windows:{alias}")

    consecutive = 0
    for row in reversed(window_rows):
        if row["state"] == "decayed":
            consecutive += 1
        else:
            break
    latest = window_rows[-1] if window_rows else None
    if invalid:
        state = "invalid"
    elif insufficient:
        state = "insufficient_data"
    elif consecutive >= policy.min_consecutive_decay_windows:
        state = "decayed_candidate"
    elif latest and latest["state"] in {"watch", "decayed"}:
        state = "watch"
    else:
        state = "healthy"
    baseline_row = {
        "schema_version": DECAY_MONITOR_SCHEMA_VERSION,
        "run_id": run_id,
        "evidence_type": evidence_type,
        "subject_alias": alias,
        "subject_ref": subject_ref,
        "metric_name": spec["metric_name"],
        "baseline_start": policy.baseline_start,
        "baseline_end": policy.baseline_end,
        "n_days": int(baseline_stats["n_days"]),
        "mean": float(baseline_stats["mean"]),
        "std": float(baseline_stats["std"]),
        "ir": float(baseline_stats["ir"]),
        "positive_rate": float(baseline_stats["positive_rate"]),
        "source_run_id": spec["source_run_id"],
        "source_report_sha256": spec["source_report_sha256"],
        "source_policy_sha256": spec["source_policy_sha256"],
    }
    baseline_row["baseline_sha256"] = _sha256(baseline_row)
    status_row = {
        "schema_version": DECAY_MONITOR_SCHEMA_VERSION,
        "run_id": run_id,
        "evidence_type": evidence_type,
        "subject_alias": alias,
        "subject_ref": subject_ref,
        "state": state,
        "baseline_mean": float(baseline_stats["mean"]),
        "baseline_ir": float(baseline_stats["ir"]),
        "mature_windows": len(window_rows),
        "latest_window_id": int(latest["window_id"]) if latest else 0,
        "latest_mean_ratio": (
            float(latest["mean_ratio"]) if latest else np.nan
        ),
        "latest_ir_ratio": (
            float(latest["ir_ratio"]) if latest else np.nan
        ),
        "latest_positive_rate_drop": (
            float(latest["positive_rate_drop"]) if latest else np.nan
        ),
        "consecutive_decay_windows": consecutive,
        "issues": ";".join(dict.fromkeys([*invalid, *insufficient])),
        "auto_retire": False,
        "auto_modify_strategy": False,
    }
    status_row["status_sha256"] = _sha256(status_row)
    for index, row in frame.iterrows():
        payload = row.to_dict()
        payload["date"] = pd.Timestamp(payload["date"]).strftime("%Y-%m-%d")
        payload["daily_sha256"] = _sha256(payload)
        frame.loc[index, "daily_sha256"] = payload["daily_sha256"]
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    return (
        baseline_row,
        window_rows,
        status_row,
        list(dict.fromkeys(invalid)),
        list(dict.fromkeys(insufficient)),
        frame.to_dict(orient="records"),
    )


def _worst_decay_state(states: Iterable[str]) -> str:
    priority = {
        "invalid": 5,
        "insufficient_data": 4,
        "decayed_candidate": 3,
        "watch": 2,
        "healthy": 1,
    }
    values = list(states)
    return max(values, key=lambda value: priority[value]) if values else "insufficient_data"


def monitor_decay(
    evidence: FactorDecayEvidence | StrategyDecayEvidence,
    *,
    policy: DecayMonitorPolicy,
    run_id: str,
    validity_issues: Iterable[str] = (),
) -> DecayMonitorResult:
    """比较冻结基线与成熟后续窗口；只生成 shadow 退役候选。"""
    if not str(run_id).strip():
        raise ValueError("run_id 不能为空")
    if not isinstance(policy, DecayMonitorPolicy):
        raise TypeError("policy 必须是 DecayMonitorPolicy")
    if isinstance(evidence, FactorDecayEvidence):
        evidence_type = "factor"
        daily_rows, specs, adapter_issues = _factor_adapter(
            evidence, policy=policy, run_id=str(run_id)
        )
    elif isinstance(evidence, StrategyDecayEvidence):
        evidence_type = "strategy"
        daily_rows, specs, adapter_issues = _strategy_adapter(
            evidence, run_id=str(run_id)
        )
    else:
        raise TypeError(
            "evidence 必须是 FactorDecayEvidence 或 StrategyDecayEvidence"
        )
    raw_daily = pd.DataFrame(daily_rows)
    baseline_rows: list[dict[str, Any]] = []
    window_rows: list[dict[str, Any]] = []
    status_rows: list[dict[str, Any]] = []
    final_daily_rows: list[dict[str, Any]] = []
    invalid = list(
        dict.fromkeys(
            [
                *[
                    str(issue)
                    for issue in validity_issues
                    if str(issue).strip()
                ],
                *adapter_issues,
            ]
        )
    )
    insufficient: list[str] = []
    for spec in specs:
        (
            baseline,
            windows,
            status,
            subject_invalid,
            subject_insufficient,
            subject_daily,
        ) = _subject_monitor(
            raw_daily,
            spec,
            policy=policy,
            run_id=str(run_id),
            evidence_type=evidence_type,
        )
        baseline_rows.append(baseline)
        window_rows.extend(windows)
        status_rows.append(status)
        final_daily_rows.extend(subject_daily)
        invalid.extend(subject_invalid)
        insufficient.extend(subject_insufficient)
    invalid = list(dict.fromkeys(invalid))
    insufficient = list(dict.fromkeys(insufficient))
    if invalid:
        overall_state = "invalid"
    elif insufficient:
        overall_state = "insufficient_data"
    else:
        overall_state = "complete"
    status_frame = pd.DataFrame(status_rows)
    if overall_state == "invalid":
        decay_state = "invalid"
    elif overall_state == "insufficient_data":
        decay_state = "insufficient_data"
    else:
        decay_state = _worst_decay_state(status_frame["state"])
    issues = tuple(dict.fromkeys([*invalid, *insufficient]))
    return DecayMonitorResult(
        baselines=pd.DataFrame(baseline_rows),
        windows=pd.DataFrame(window_rows),
        daily=pd.DataFrame(final_daily_rows),
        status=status_frame,
        policy=policy,
        run_id=str(run_id),
        evidence_type=evidence_type,
        overall_state=overall_state,
        decay_state=decay_state,
        validity_issues=issues,
    )


__all__ = [
    "DECAY_MONITOR_SCHEMA_VERSION",
    "DECAY_STATES",
    "DecayMonitorPolicy",
    "FactorDecayEvidence",
    "StrategyDecayEvidence",
    "DecayMonitorResult",
    "monitor_decay",
]
