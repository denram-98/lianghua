"""外部候选因子的本地校验与可复现证据报告。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import hashlib
import json
from pathlib import Path
import time
from typing import Any

import numpy as np
import pandas as pd

from quant.ops.run_safety import atomic_write_csv, atomic_write_json

from .catalog import ExternalFactorCatalog

VALIDATION_SCHEMA_VERSION = 2


def _dataframe_sha256(frame: pd.DataFrame) -> str:
    normalized = frame.copy()
    if {"date", "code"}.issubset(normalized.columns):
        normalized["date"] = pd.to_datetime(
            normalized["date"],
            errors="raise",
        ).dt.normalize()
        normalized["code"] = normalized["code"].astype(str)
        normalized = normalized.sort_values(["date", "code"])
    schema = "|".join(
        f"{column}:{normalized[column].dtype}"
        for column in normalized.columns
    ).encode("utf-8")
    values = pd.util.hash_pandas_object(
        normalized,
        index=False,
    ).values.tobytes()
    return hashlib.sha256(schema + b"\0" + values).hexdigest()


def _payload_sha256(payload: dict[str, Any]) -> str:
    content = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def _frames_equal(
    left: pd.DataFrame,
    right: pd.DataFrame,
) -> bool:
    try:
        pd.testing.assert_frame_equal(
            left.reset_index(drop=True),
            right.reset_index(drop=True),
            check_exact=False,
            rtol=1e-12,
            atol=1e-12,
        )
    except AssertionError:
        return False
    return True


def _restrict_to_eligible_pairs(
    values: pd.DataFrame,
    eligible_pairs: pd.DataFrame | None,
) -> tuple[pd.DataFrame, str | None]:
    if eligible_pairs is None:
        return values, None
    required = {"date", "code"}
    missing = sorted(required - set(eligible_pairs.columns))
    if missing:
        raise ValueError(
            "eligible_pairs 缺少列: " + ", ".join(missing)
        )
    pairs = eligible_pairs[["date", "code"]].copy()
    pairs["date"] = pd.to_datetime(
        pairs["date"], errors="raise"
    ).dt.normalize()
    pairs["code"] = pairs["code"].astype(str)
    if pairs.duplicated(["date", "code"]).any():
        raise ValueError("eligible_pairs 存在重复 date+code")
    pairs = pairs.sort_values(["date", "code"]).reset_index(drop=True)
    restricted = values.merge(
        pairs,
        on=["date", "code"],
        how="inner",
        validate="one_to_one",
    )
    if restricted.empty:
        raise ValueError("eligible_pairs 与候选计算结果没有交集")
    return (
        restricted.sort_values(["date", "code"]).reset_index(drop=True),
        _dataframe_sha256(pairs),
    )


def validate_external_candidates(
    prices: pd.DataFrame,
    catalog: ExternalFactorCatalog,
    *,
    factor_refs: Iterable[str] | None = None,
    eligible_pairs: pd.DataFrame | None = None,
    calculation_context: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], pd.DataFrame, pd.DataFrame]:
    """计算候选并执行确定性、时间安全和数值完整性门禁。

    返回 report、inventory 和 candidate values。报告中的 evidence_hash
    排除机器相关的耗时字段，因此相同证据可得到稳定哈希。
    """
    selected = catalog.selected(
        catalog.computable_factor_refs if factor_refs is None else factor_refs
    )
    if not selected:
        raise ValueError("至少需要选择一个外部候选因子")
    references = [factor.factor_ref for factor in selected]
    zoo = catalog.build_zoo(references)

    started = time.perf_counter()
    full_values = zoo.compute_many(prices, references)
    elapsed = time.perf_counter() - started

    issues: list[str] = []
    numeric = full_values.drop(columns=["date", "code"])
    if np.isinf(numeric.to_numpy(dtype=float)).any():
        issues.append("candidate output contains +/-inf")

    shuffled = prices.sample(frac=1.0, random_state=20260729)
    repeated = zoo.compute_many(shuffled, references)
    deterministic = _frames_equal(full_values, repeated)
    if not deterministic:
        issues.append("candidate output depends on input row order")

    dates = sorted(pd.to_datetime(prices["date"]).dt.normalize().unique())
    causal = False
    probe_date: str | None = None
    if len(dates) < 4:
        issues.append("too few dates for causal sentinel")
    else:
        probe = pd.Timestamp(dates[(len(dates) * 3) // 4])
        probe_date = probe.date().isoformat()
        corrupted = prices.copy()
        future = pd.to_datetime(corrupted["date"]).dt.normalize() > probe
        required = sorted(
            {
                column
                for factor in selected
                for column in factor.required_columns
            }
        )
        numeric_inputs = [
            column
            for column in required
            if column in corrupted
            and pd.api.types.is_numeric_dtype(corrupted[column])
            and not pd.api.types.is_bool_dtype(corrupted[column])
        ]
        for column in numeric_inputs:
            corrupted[column] = corrupted[column].astype(float)
            corrupted.loc[future, column] = (
                corrupted.loc[future, column] * 1.718281828
                + 0.123456789
            )
        changed = zoo.compute_many(corrupted, references)
        baseline_past = full_values.loc[full_values["date"] <= probe]
        changed_past = changed.loc[changed["date"] <= probe]
        causal = _frames_equal(baseline_past, changed_past)
        if not causal:
            issues.append("future input changes values at or before probe date")

    values, eligibility_sha256 = _restrict_to_eligible_pairs(
        full_values,
        eligible_pairs,
    )

    metrics: list[dict[str, Any]] = []
    for factor in selected:
        series = values[factor.output_column]
        valid = series.notna()
        valid_dates = values.loc[valid, "date"]
        metrics.append(
            {
                "factor_ref": factor.factor_ref,
                "output_column": factor.output_column,
                "parameters_sha256": zoo.parameter_hash(factor.factor_ref),
                "rows": int(len(series)),
                "valid_rows": int(valid.sum()),
                "coverage_ratio": float(valid.mean()),
                "first_valid_date": (
                    pd.Timestamp(valid_dates.min()).date().isoformat()
                    if not valid_dates.empty
                    else None
                ),
                "last_valid_date": (
                    pd.Timestamp(valid_dates.max()).date().isoformat()
                    if not valid_dates.empty
                    else None
                ),
                "minimum": (
                    float(series[valid].min()) if valid.any() else None
                ),
                "maximum": (
                    float(series[valid].max()) if valid.any() else None
                ),
            }
        )

    catalog_snapshot = catalog.snapshot()
    evidence: dict[str, Any] = {
        "schema_version": VALIDATION_SCHEMA_VERSION,
        "status": "validated" if not issues else "invalid",
        "catalog_hash": catalog_snapshot["catalog_hash"],
        "data_sha256": _dataframe_sha256(prices),
        "rows": int(len(prices)),
        "output_rows": int(len(values)),
        "eligibility_sha256": eligibility_sha256,
        "calculation_context": (
            dict(calculation_context)
            if calculation_context is not None
            else None
        ),
        "dates": int(len(dates)),
        "codes": int(prices["code"].astype(str).nunique()),
        "factor_refs": references,
        "deterministic": deterministic,
        "causal_sentinel": causal,
        "causal_probe_date": probe_date,
        "issues": issues,
        "metrics": metrics,
        "formal_strategy_modified": False,
        "auto_promote": False,
    }
    evidence["evidence_hash"] = _payload_sha256(evidence)
    report = {
        **evidence,
        "compute_seconds": elapsed,
    }
    inventory = pd.DataFrame(
        [factor.metadata() for factor in selected]
    )
    return report, inventory, values


def write_external_candidate_validation(
    output_dir: str | Path,
    *,
    report: dict[str, Any],
    inventory: pd.DataFrame,
    values: pd.DataFrame,
) -> tuple[Path, Path, Path]:
    """原子写出候选目录、校验报告和完整候选值。"""
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    inventory_path = target / "candidate_inventory.csv"
    report_path = target / "candidate_validation_report.json"
    values_path = target / "candidate_values.csv"
    atomic_write_csv(inventory_path, inventory)
    atomic_write_json(report_path, report)
    atomic_write_csv(values_path, values)
    return inventory_path, report_path, values_path
