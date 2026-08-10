"""固定 OOS 因子暴露分析与去重候选审查。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd


FACTOR_EXPOSURE_SCHEMA_VERSION = 1
PAIR_CLASSIFICATIONS = (
    "distinct",
    "overlapping_but_incremental",
    "redundant_candidate",
    "insufficient_data",
    "invalid",
)
_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _clean_scalar(value: Any) -> Any:
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        return _clean_scalar(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {str(key): _clean_scalar(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _require_sha256(value: str, *, field: str) -> str:
    result = str(value)
    if not _SHA256_PATTERN.fullmatch(result):
        raise ValueError(f"{field} 必须是 SHA-256")
    return result


def _require_factor_ref(value: str) -> str:
    result = str(value)
    factor_id, separator, version = result.rpartition("@")
    if (
        not separator
        or not _ID_PATTERN.fullmatch(factor_id)
        or not _VERSION_PATTERN.fullmatch(version)
    ):
        raise ValueError("factor_ref 必须包含 lower_snake_case@SemVer")
    return result


@dataclass(frozen=True)
class FactorInstance:
    """进入本次暴露审查的确切 Alpha Zoo 因子实例。"""

    output_column: str
    factor_ref: str
    parameters_sha256: str

    def __post_init__(self) -> None:
        output = str(self.output_column).strip()
        if not _ID_PATTERN.fullmatch(output):
            raise ValueError("output_column 必须是 lower_snake_case")
        object.__setattr__(self, "output_column", output)
        object.__setattr__(self, "factor_ref", _require_factor_ref(self.factor_ref))
        object.__setattr__(
            self,
            "parameters_sha256",
            _require_sha256(
                self.parameters_sha256, field="parameters_sha256"
            ),
        )

    @property
    def instance_id(self) -> str:
        return f"{self.factor_ref}#{self.parameters_sha256}"

    def to_dict(self) -> dict[str, str]:
        return {
            "output_column": self.output_column,
            "factor_ref": self.factor_ref,
            "parameters_sha256": self.parameters_sha256,
            "instance_id": self.instance_id,
        }


@dataclass(frozen=True)
class FactorExposurePolicy:
    """固定 OOS 暴露与去重判定契约。"""

    fixed_oos_start: str
    fixed_oos_end: str
    min_cross_section: int = 20
    min_pair_days: int = 120
    min_pair_coverage: float = 0.90
    max_abs_rank_correlation: float = 0.80
    min_incremental_ic: float = 0.005
    max_unknown_industry_ratio: float = 0.01

    def __post_init__(self) -> None:
        start = pd.Timestamp(self.fixed_oos_start).normalize()
        end = pd.Timestamp(self.fixed_oos_end).normalize()
        if end < start:
            raise ValueError("fixed_oos_end 不能早于 fixed_oos_start")
        object.__setattr__(self, "fixed_oos_start", start.strftime("%Y-%m-%d"))
        object.__setattr__(self, "fixed_oos_end", end.strftime("%Y-%m-%d"))
        if int(self.min_cross_section) < 3:
            raise ValueError("min_cross_section 至少为 3")
        if int(self.min_pair_days) <= 0:
            raise ValueError("min_pair_days 必须为正整数")
        for field in (
            "min_pair_coverage",
            "max_abs_rank_correlation",
            "max_unknown_industry_ratio",
        ):
            value = float(getattr(self, field))
            if not 0 <= value <= 1:
                raise ValueError(f"{field} 必须在 [0, 1] 内")
        if float(self.min_incremental_ic) < 0:
            raise ValueError("min_incremental_ic 不能为负数")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FactorExposureResult:
    """暴露证据及 shadow 去重分类；永不修改 Strategy Specification。"""

    factors: pd.DataFrame
    pairs: pd.DataFrame
    daily_pairs: pd.DataFrame
    industries: pd.DataFrame
    policy: FactorExposurePolicy
    factor_instances: tuple[FactorInstance, ...]
    run_id: str
    bench_policy_sha256: str
    bench_report_sha256: str
    validity_issues: tuple[str, ...]
    overall_state: str
    industry_review_mode: str = "required"
    auto_modify_strategy: bool = False

    def report(self) -> dict[str, Any]:
        payload = {
            "schema_version": FACTOR_EXPOSURE_SCHEMA_VERSION,
            "run_id": self.run_id,
            "overall_state": self.overall_state,
            "industry_review_mode": self.industry_review_mode,
            "auto_modify_strategy": False,
            "validity_issues": list(self.validity_issues),
            "policy": self.policy.to_dict(),
            "policy_sha256": _sha256(self.policy.to_dict()),
            "bench_policy_sha256": self.bench_policy_sha256,
            "bench_report_sha256": self.bench_report_sha256,
            "style_exposures": {
                "size": {
                    "state": "unavailable",
                    "reason": "pit_size_exposure_not_provided",
                    "proxy_used": False,
                }
            },
            "factor_instances": [
                instance.to_dict() for instance in self.factor_instances
            ],
            "factors": _records(self.factors),
            "pairs": _records(self.pairs),
            "industry_exposures": _records(self.industries),
            "daily_pairs": _records(self.daily_pairs),
        }
        payload["report_sha256"] = _sha256(payload)
        return payload

    def write(self, output_dir: str | Path) -> list[Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        artifacts = [
            target / "factor_exposure_factors.csv",
            target / "factor_exposure_pairs.csv",
            target / "factor_exposure_daily_pairs.csv",
            target / "factor_exposure_industries.csv",
            target / "factor_exposure_report.json",
        ]
        for path, frame in zip(
            artifacts[:4],
            (self.factors, self.pairs, self.daily_pairs, self.industries),
        ):
            _atomic_write_csv(path, frame)
        _atomic_write_json(artifacts[4], self.report())
        return artifacts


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


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                payload,
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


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
        if label == "signals":
            factor_missing = sorted(required - {"date", "code"} - set(frame.columns))
            if factor_missing:
                raise ValueError(
                    "signals 缺少因子列: " + ", ".join(factor_missing)
                )
        raise ValueError(f"{label} 缺少列: {', '.join(missing)}")
    result = frame.copy()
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


def _rank_correlation(left: np.ndarray, right: np.ndarray) -> float:
    x = pd.Series(left).rank(method="average").to_numpy(dtype=float, copy=True)
    y = pd.Series(right).rank(method="average").to_numpy(dtype=float, copy=True)
    x -= x.mean()
    y -= y.mean()
    denominator = float(np.linalg.norm(x) * np.linalg.norm(y))
    if denominator <= 1e-12:
        return float("nan")
    return float(np.dot(x, y) / denominator)


def _incremental_rank_ic(
    target: np.ndarray,
    control: np.ndarray,
    forward_return: np.ndarray,
) -> float:
    target_rank = pd.Series(target).rank(method="average").to_numpy(dtype=float, copy=True)
    control_rank = pd.Series(control).rank(method="average").to_numpy(dtype=float, copy=True)
    return_rank = (
        pd.Series(forward_return)
        .rank(method="average")
        .to_numpy(dtype=float, copy=True)
    )
    target_rank -= target_rank.mean()
    control_rank -= control_rank.mean()
    denominator = float(np.dot(control_rank, control_rank))
    if denominator <= 1e-12:
        residual = target_rank
    else:
        residual = target_rank - (
            float(np.dot(target_rank, control_rank)) / denominator
        ) * control_rank
    return_rank -= return_rank.mean()
    residual_norm = float(np.linalg.norm(residual))
    return_norm = float(np.linalg.norm(return_rank))
    if residual_norm <= 1e-12:
        return 0.0
    if return_norm <= 1e-12:
        return float("nan")
    return float(np.dot(residual, return_rank) / (residual_norm * return_norm))


def _pair_decision(
    *,
    n_days: int,
    coverage: float,
    mean_abs_correlation: float,
    left_incremental_ic: float,
    right_incremental_ic: float,
    policy: FactorExposurePolicy,
) -> tuple[str, bool, bool, str]:
    failures: list[str] = []
    if n_days < policy.min_pair_days:
        failures.append("min_pair_days")
    if coverage < policy.min_pair_coverage:
        failures.append("min_pair_coverage")
    if (
        not math.isfinite(mean_abs_correlation)
        or not math.isfinite(left_incremental_ic)
        or not math.isfinite(right_incremental_ic)
    ):
        failures.append("non_finite_pair_metric")
    if failures:
        return "insufficient_data", False, False, ";".join(failures)
    if mean_abs_correlation < policy.max_abs_rank_correlation:
        return "distinct", False, False, ""
    left_redundant = left_incremental_ic < policy.min_incremental_ic
    right_redundant = right_incremental_ic < policy.min_incremental_ic
    if left_redundant or right_redundant:
        return (
            "redundant_candidate",
            left_redundant,
            right_redundant,
            "",
        )
    return "overlapping_but_incremental", False, False, ""


def analyze_factor_exposures(
    signals: pd.DataFrame,
    forward_returns: pd.DataFrame,
    exposures: pd.DataFrame | None,
    *,
    factor_instances: Iterable[FactorInstance],
    policy: FactorExposurePolicy,
    run_id: str,
    bench_policy_sha256: str,
    bench_report_sha256: str,
    validity_issues: Iterable[str] = (),
    industry_review_mode: str = "required",
) -> FactorExposureResult:
    """在固定 OOS 上生成暴露与去重 shadow 证据。"""
    instances = tuple(factor_instances)
    if not instances:
        raise ValueError("因子暴露审查至少需要一个 FactorInstance")
    if any(not isinstance(item, FactorInstance) for item in instances):
        raise TypeError("factor_instances 只能包含 FactorInstance")
    outputs = [item.output_column for item in instances]
    instance_ids = [item.instance_id for item in instances]
    if len(outputs) != len(set(outputs)):
        raise ValueError("FactorInstance output_column 必须唯一")
    if len(instance_ids) != len(set(instance_ids)):
        raise ValueError("FactorInstance 身份必须唯一")
    if not str(run_id).strip():
        raise ValueError("run_id 不能为空")
    _require_sha256(bench_policy_sha256, field="bench_policy_sha256")
    _require_sha256(bench_report_sha256, field="bench_report_sha256")

    left = _normalise_frame(
        signals,
        label="signals",
        required={"date", "code", *outputs},
    )
    right = _normalise_frame(
        forward_returns,
        label="forward_returns",
        required={"date", "code", "forward_return"},
    )
    if industry_review_mode not in {"required", "disabled"}:
        raise ValueError("industry_review_mode 必须是 required/disabled")
    if industry_review_mode == "required":
        if exposures is None:
            raise ValueError("required 行业审查必须提供 exposures")
        exposure_frame = _normalise_frame(
            exposures,
            label="exposures",
            required={"date", "code", "industry"},
        )
    else:
        if exposures is not None:
            raise ValueError(
                "disabled 行业审查必须传 exposures=None，禁止静态行业误入报告"
            )
        exposure_frame = None
    for output in outputs:
        left[output] = pd.to_numeric(left[output], errors="coerce")
    right["forward_return"] = pd.to_numeric(
        right["forward_return"], errors="coerce"
    )
    start = pd.Timestamp(policy.fixed_oos_start)
    end = pd.Timestamp(policy.fixed_oos_end)
    left = left[left["date"].between(start, end)]
    right = right[
        right["date"].between(start, end)
        & right["forward_return"].notna()
    ]
    if exposure_frame is not None:
        exposure_frame = exposure_frame[
            exposure_frame["date"].between(start, end)
        ]
        signal_exposures = left[["date", "code", *outputs]].merge(
            exposure_frame[["date", "code", "industry"]],
            on=["date", "code"],
            how="left",
            validate="one_to_one",
        )
    else:
        signal_exposures = left[["date", "code", *outputs]].copy()
    factor_rows: list[dict[str, Any]] = []
    industry_rows: list[dict[str, Any]] = []
    coverage_breach = False
    for instance in instances:
        valid = signal_exposures[
            signal_exposures[instance.output_column].notna()
        ].copy()
        if industry_review_mode == "disabled":
            factor_rows.append(
                {
                    **instance.to_dict(),
                    "n_signal_rows": int(len(valid)),
                    "n_signal_days": int(valid["date"].nunique()),
                    "industry_review_state": "disabled_for_pair_only_review",
                    "n_industry_days": 0,
                    "unknown_industry_ratio": np.nan,
                    "mean_abs_industry_exposure": np.nan,
                    "p95_abs_industry_exposure": np.nan,
                    "max_abs_industry_exposure": np.nan,
                }
            )
            continue
        industry_text = valid["industry"].astype("string").str.strip()
        unknown = (
            valid["industry"].isna()
            | industry_text.eq("")
            | industry_text.str.upper().eq("UNKNOWN")
        )
        unknown_ratio = float(unknown.mean()) if len(valid) else 1.0
        if unknown_ratio > policy.max_unknown_industry_ratio:
            coverage_breach = True
        known = valid.loc[~unknown].copy()
        grouped = (
            known.groupby(["date", "industry"], sort=True)[
                instance.output_column
            ]
            .agg(["size", "mean"])
            .reset_index()
        )
        for row in grouped.itertuples(index=False):
            industry_rows.append(
                {
                    "date": row.date,
                    "output_column": instance.output_column,
                    "factor_ref": instance.factor_ref,
                    "parameters_sha256": instance.parameters_sha256,
                    "industry": str(row.industry),
                    "n": int(row.size),
                    "mean_signal": float(row.mean),
                    "abs_mean_signal": abs(float(row.mean)),
                }
            )
        abs_means = grouped["mean"].abs()
        factor_rows.append(
            {
                **instance.to_dict(),
                "n_signal_rows": int(len(valid)),
                "n_signal_days": int(valid["date"].nunique()),
                "industry_review_state": "reviewed",
                "n_industry_days": int(grouped["date"].nunique()),
                "unknown_industry_ratio": unknown_ratio,
                "mean_abs_industry_exposure": (
                    float(abs_means.mean()) if len(abs_means) else np.nan
                ),
                "p95_abs_industry_exposure": (
                    float(abs_means.quantile(0.95))
                    if len(abs_means)
                    else np.nan
                ),
                "max_abs_industry_exposure": (
                    float(abs_means.max()) if len(abs_means) else np.nan
                ),
            }
        )

    issues = list(
        dict.fromkeys(str(issue) for issue in validity_issues if str(issue))
    )
    if coverage_breach:
        issues.append("industry_coverage_below_contract")
    issues = list(dict.fromkeys(issues))

    authoritative = right[["date", "code", "forward_return"]].merge(
        left[["date", "code", *outputs]],
        on=["date", "code"],
        how="left",
        validate="one_to_one",
    )
    total_rows = len(authoritative)
    pair_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    for left_instance, right_instance in combinations(instances, 2):
        valid_pair_rows = 0
        daily_for_pair: list[dict[str, Any]] = []
        for date_value, cross_section in authoritative.groupby(
            "date", sort=True
        ):
            valid = cross_section[
                [
                    left_instance.output_column,
                    right_instance.output_column,
                    "forward_return",
                ]
            ].dropna()
            valid_pair_rows += len(valid)
            if len(valid) < policy.min_cross_section:
                continue
            left_values = valid[left_instance.output_column].to_numpy(
                dtype=float
            )
            right_values = valid[right_instance.output_column].to_numpy(
                dtype=float
            )
            returns = valid["forward_return"].to_numpy(dtype=float)
            correlation = _rank_correlation(left_values, right_values)
            left_ic = _incremental_rank_ic(
                left_values, right_values, returns
            )
            right_ic = _incremental_rank_ic(
                right_values, left_values, returns
            )
            if not math.isfinite(correlation):
                continue
            daily = {
                "date": pd.Timestamp(date_value),
                "left_output_column": left_instance.output_column,
                "right_output_column": right_instance.output_column,
                "n": int(len(valid)),
                "rank_correlation": correlation,
                "abs_rank_correlation": abs(correlation),
                "left_incremental_ic": left_ic,
                "right_incremental_ic": right_ic,
            }
            daily_for_pair.append(daily)
            daily_rows.append(daily)
        daily_frame = pd.DataFrame(daily_for_pair)
        n_days = len(daily_frame)
        coverage = float(valid_pair_rows / total_rows) if total_rows else 0.0
        mean_corr = (
            float(daily_frame["rank_correlation"].mean())
            if n_days
            else np.nan
        )
        mean_abs_corr = (
            float(daily_frame["abs_rank_correlation"].mean())
            if n_days
            else np.nan
        )
        left_incremental = (
            float(daily_frame["left_incremental_ic"].mean())
            if n_days
            else np.nan
        )
        right_incremental = (
            float(daily_frame["right_incremental_ic"].mean())
            if n_days
            else np.nan
        )
        counterfactual, left_redundant, right_redundant, failed = (
            _pair_decision(
                n_days=n_days,
                coverage=coverage,
                mean_abs_correlation=mean_abs_corr,
                left_incremental_ic=left_incremental,
                right_incremental_ic=right_incremental,
                policy=policy,
            )
        )
        classification = "invalid" if issues else counterfactual
        pair_rows.append(
            {
                "left_output_column": left_instance.output_column,
                "left_factor_ref": left_instance.factor_ref,
                "left_parameters_sha256": left_instance.parameters_sha256,
                "right_output_column": right_instance.output_column,
                "right_factor_ref": right_instance.factor_ref,
                "right_parameters_sha256": right_instance.parameters_sha256,
                "n_days": int(n_days),
                "pair_coverage": coverage,
                "mean_rank_correlation": mean_corr,
                "mean_abs_rank_correlation": mean_abs_corr,
                "left_incremental_ic_mean": left_incremental,
                "right_incremental_ic_mean": right_incremental,
                "left_redundant_candidate": bool(left_redundant),
                "right_redundant_candidate": bool(right_redundant),
                "classification": classification,
                "counterfactual_classification": counterfactual,
                "gates_failed": failed,
            }
        )

    factors = pd.DataFrame(factor_rows)
    pairs = pd.DataFrame(pair_rows)
    daily_pairs = pd.DataFrame(daily_rows)
    industries = pd.DataFrame(industry_rows)
    review_days = (
        factors["n_signal_days"]
        if industry_review_mode == "disabled"
        else factors["n_industry_days"]
    )
    factors["counterfactual_state"] = np.where(
        review_days >= policy.min_pair_days,
        "reviewed",
        "insufficient_data",
    )
    factor_insufficient = factors["counterfactual_state"].eq(
        "insufficient_data"
    ).any()
    pair_insufficient = bool(
        len(pairs)
        and pairs["counterfactual_classification"].eq(
            "insufficient_data"
        ).any()
    )
    if issues:
        overall_state = "invalid"
        factors["state"] = "invalid"
    elif factor_insufficient or pair_insufficient:
        overall_state = "insufficient_data"
        factors["state"] = factors["counterfactual_state"]
    else:
        overall_state = "reviewed"
        factors["state"] = factors["counterfactual_state"]

    return FactorExposureResult(
        factors=factors,
        pairs=pairs,
        daily_pairs=daily_pairs,
        industries=industries,
        policy=policy,
        factor_instances=instances,
        run_id=str(run_id),
        bench_policy_sha256=bench_policy_sha256,
        bench_report_sha256=bench_report_sha256,
        validity_issues=tuple(issues),
        overall_state=overall_state,
        industry_review_mode=industry_review_mode,
    )


__all__ = [
    "FACTOR_EXPOSURE_SCHEMA_VERSION",
    "PAIR_CLASSIFICATIONS",
    "FactorExposurePolicy",
    "FactorExposureResult",
    "FactorInstance",
    "analyze_factor_exposures",
]
