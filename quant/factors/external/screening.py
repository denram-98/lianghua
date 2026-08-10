"""不使用收益标签的外部候选因子预筛选。

该阶段只检查信号是否可研究：预热后覆盖、有效截面、截面离散度、
秩变化与候选间重叠。它不判断 alpha 有效性，也不修改正式策略。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quant.ops.run_safety import atomic_write_csv, atomic_write_json

SCREENING_SCHEMA_VERSION = 1
SCREENING_STATES = (
    "screened_in",
    "screened_out",
    "insufficient_data",
    "invalid",
)


def _hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    clean = frame.astype(object).where(pd.notna(frame), None)
    return clean.to_dict(orient="records")


@dataclass(frozen=True)
class CandidateScreenPolicy:
    min_post_warmup_coverage: float = 0.90
    min_valid_days: int = 60
    min_cross_section: int = 20
    min_nonconstant_day_ratio: float = 0.95
    max_mean_rank_turnover: float = 0.50
    overlap_abs_rank_correlation: float = 0.90

    def __post_init__(self) -> None:
        for field in (
            "min_post_warmup_coverage",
            "min_nonconstant_day_ratio",
            "max_mean_rank_turnover",
            "overlap_abs_rank_correlation",
        ):
            value = float(getattr(self, field))
            if not 0 <= value <= 1:
                raise ValueError(f"{field} 必须在 [0, 1] 内")
        if int(self.min_valid_days) <= 0:
            raise ValueError("min_valid_days 必须为正整数")
        if int(self.min_cross_section) < 3:
            raise ValueError("min_cross_section 至少为 3")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CandidateScreenResult:
    factors: pd.DataFrame
    pairs: pd.DataFrame
    daily_pairs: pd.DataFrame
    policy: CandidateScreenPolicy
    catalog_hash: str
    validation_evidence_hash: str
    auto_promote: bool = False
    formal_strategy_modified: bool = False

    @property
    def screened_factor_columns(self) -> tuple[str, ...]:
        if self.factors.empty:
            return ()
        return tuple(
            self.factors.loc[
                self.factors["state"].eq("screened_in"),
                "output_column",
            ].astype(str)
        )

    def report(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": SCREENING_SCHEMA_VERSION,
            "catalog_hash": self.catalog_hash,
            "validation_evidence_hash": self.validation_evidence_hash,
            "policy": self.policy.to_dict(),
            "all_screened_in": bool(
                len(self.factors)
                and self.factors["state"].eq("screened_in").all()
            ),
            "screened_factor_columns": list(
                self.screened_factor_columns
            ),
            "auto_promote": False,
            "formal_strategy_modified": False,
            "factors": _records(self.factors),
            "pairs": _records(self.pairs),
        }
        payload["evidence_hash"] = _hash(payload)
        return payload

    def write(
        self,
        output_dir: str | Path,
    ) -> tuple[Path, Path, Path, Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        factor_path = target / "candidate_screen_factors.csv"
        pair_path = target / "candidate_screen_pairs.csv"
        daily_path = target / "candidate_screen_daily_pairs.csv"
        report_path = target / "candidate_screen_report.json"
        atomic_write_csv(factor_path, self.factors)
        atomic_write_csv(pair_path, self.pairs)
        atomic_write_csv(daily_path, self.daily_pairs)
        atomic_write_json(report_path, self.report())
        return factor_path, pair_path, daily_path, report_path


def _rank_turnover(
    values: pd.DataFrame,
    output_column: str,
) -> float:
    ranked = values[["date", "code", output_column]].copy()
    ranked["rank"] = ranked.groupby("date")[output_column].rank(
        method="average",
        pct=True,
    )
    ranked = ranked.sort_values(["code", "date"])
    changes = ranked.groupby("code")["rank"].diff().abs().dropna()
    return float(changes.mean()) if len(changes) else float("nan")


def screen_external_candidates(
    values: pd.DataFrame,
    *,
    factor_metadata: pd.DataFrame,
    policy: CandidateScreenPolicy,
    catalog_hash: str,
    validation_evidence_hash: str,
) -> CandidateScreenResult:
    required_meta = {"factor_ref", "output_column"}
    missing_meta = sorted(required_meta - set(factor_metadata.columns))
    if missing_meta:
        raise ValueError(
            "candidate metadata 缺少列: " + ", ".join(missing_meta)
        )
    missing_keys = sorted({"date", "code"} - set(values.columns))
    if missing_keys:
        raise ValueError(
            "candidate values 缺少列: " + ", ".join(missing_keys)
        )
    frame = values.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="raise").dt.normalize()
    frame["code"] = frame["code"].astype(str)
    if frame.duplicated(["date", "code"]).any():
        raise ValueError("candidate values 存在重复 date+code")
    if factor_metadata["factor_ref"].astype(str).duplicated().any():
        raise ValueError("candidate metadata 存在重复 factor_ref")
    if factor_metadata["output_column"].astype(str).duplicated().any():
        raise ValueError("candidate metadata 存在重复 output_column")

    factor_rows: list[dict[str, Any]] = []
    outputs: list[str] = []
    for meta in factor_metadata.to_dict(orient="records"):
        output = str(meta["output_column"])
        outputs.append(output)
        if output not in frame.columns:
            factor_rows.append(
                {
                    "factor_ref": str(meta["factor_ref"]),
                    "output_column": output,
                    "state": "invalid",
                    "first_valid_date": None,
                    "valid_days": 0,
                    "post_warmup_coverage": 0.0,
                    "nonconstant_day_ratio": 0.0,
                    "mean_rank_turnover": None,
                    "gates_failed": "missing_output_column",
                }
            )
            continue
        series = pd.to_numeric(frame[output], errors="coerce")
        invalid_numeric = frame[output].notna() & series.isna()
        finite = np.isfinite(series.dropna().to_numpy(dtype=float)).all()
        valid = series.notna()
        valid_dates = frame.loc[valid, "date"]
        if invalid_numeric.any() or not finite:
            state = "invalid"
            failed = "non_numeric_or_non_finite"
            first_valid = None
            valid_days = 0
            coverage = 0.0
            nonconstant_ratio = 0.0
            turnover = float("nan")
        elif valid_dates.empty:
            state = "insufficient_data"
            failed = "no_valid_values"
            first_valid = None
            valid_days = 0
            coverage = 0.0
            nonconstant_ratio = 0.0
            turnover = float("nan")
        else:
            first_valid_timestamp = pd.Timestamp(valid_dates.min())
            first_valid = first_valid_timestamp.date().isoformat()
            active = frame["date"] >= first_valid_timestamp
            coverage = float(series.loc[active].notna().mean())
            daily = (
                frame.assign(_value=series)
                .loc[active]
                .groupby("date")["_value"]
                .agg(["count", "nunique"])
            )
            eligible = daily["count"] >= policy.min_cross_section
            valid_days = int(eligible.sum())
            nonconstant_ratio = (
                float(daily.loc[eligible, "nunique"].gt(1).mean())
                if eligible.any()
                else 0.0
            )
            turnover = _rank_turnover(
                frame.assign(**{output: series}),
                output,
            )
            gates: list[str] = []
            if coverage < policy.min_post_warmup_coverage:
                gates.append("min_post_warmup_coverage")
            if valid_days < policy.min_valid_days:
                gates.append("min_valid_days")
            if nonconstant_ratio < policy.min_nonconstant_day_ratio:
                gates.append("min_nonconstant_day_ratio")
            if (
                np.isfinite(turnover)
                and turnover > policy.max_mean_rank_turnover
            ):
                gates.append("max_mean_rank_turnover")
            state = "screened_out" if gates else "screened_in"
            failed = ",".join(gates)
        factor_rows.append(
            {
                "factor_ref": str(meta["factor_ref"]),
                "output_column": output,
                "state": state,
                "first_valid_date": first_valid,
                "valid_days": valid_days,
                "post_warmup_coverage": coverage,
                "nonconstant_day_ratio": nonconstant_ratio,
                "mean_rank_turnover": turnover,
                "gates_failed": failed,
            }
        )

    pair_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    for left_index, left in enumerate(outputs):
        if left not in frame:
            continue
        for right in outputs[left_index + 1 :]:
            if right not in frame:
                continue
            correlations: list[float] = []
            for date, cross_section in frame.groupby("date", sort=True):
                valid = cross_section[[left, right]].dropna()
                if len(valid) < policy.min_cross_section:
                    continue
                if valid[left].nunique() <= 1 or valid[right].nunique() <= 1:
                    continue
                correlation = valid[left].corr(
                    valid[right],
                    method="spearman",
                )
                if pd.isna(correlation):
                    continue
                correlations.append(float(correlation))
                daily_rows.append(
                    {
                        "date": date,
                        "left_output_column": left,
                        "right_output_column": right,
                        "n": int(len(valid)),
                        "rank_correlation": float(correlation),
                        "abs_rank_correlation": abs(float(correlation)),
                    }
                )
            mean_abs = (
                float(np.mean(np.abs(correlations)))
                if correlations
                else float("nan")
            )
            pair_rows.append(
                {
                    "left_output_column": left,
                    "right_output_column": right,
                    "n_days": len(correlations),
                    "mean_rank_correlation": (
                        float(np.mean(correlations))
                        if correlations
                        else float("nan")
                    ),
                    "mean_abs_rank_correlation": mean_abs,
                    "classification": (
                        "overlap_review"
                        if np.isfinite(mean_abs)
                        and mean_abs
                        >= policy.overlap_abs_rank_correlation
                        else (
                            "distinct"
                            if correlations
                            else "insufficient_data"
                        )
                    ),
                    "auto_drop": False,
                }
            )

    return CandidateScreenResult(
        factors=pd.DataFrame(factor_rows),
        pairs=pd.DataFrame(pair_rows),
        daily_pairs=pd.DataFrame(daily_rows),
        policy=policy,
        catalog_hash=str(catalog_hash),
        validation_evidence_hash=str(validation_evidence_hash),
    )
