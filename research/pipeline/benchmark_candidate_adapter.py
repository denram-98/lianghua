"""在真实 PIT 行情上评估已绑定或拟绑定候选适配器的性能预算。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time
from typing import Any

import pandas as pd

try:
    from ._common import (
        RESEARCH_ROOT,
        build_tradable_universe,
        load_candidate_membership,
        load_experiment,
        load_prices,
    )
except ImportError:
    from _common import (
        RESEARCH_ROOT,
        build_tradable_universe,
        load_candidate_membership,
        load_experiment,
        load_prices,
    )

from quant.factors.external import load_external_factor_catalog
from quant.factors.external.adapters import ADAPTERS
from quant.factors.external.context import attach_pit_membership_context
from quant.factors.external.evidence import write_immutable_evidence_json


def _sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _frame_sha256(frame: pd.DataFrame) -> str:
    normalized = frame.copy()
    normalized["date"] = pd.to_datetime(
        normalized["date"], errors="raise"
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


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="真实 PIT 数据上的通用候选适配器性能预算",
    )
    parser.add_argument("--factor-ref", required=True)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument("--max-seconds", type=float, default=10.0)
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "performance"
            / "candidate_adapter_performance.json"
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    if args.max_seconds <= 0:
        raise ValueError("max-seconds 必须为正数")
    catalog = load_external_factor_catalog(args.catalog)
    factor = catalog.selected([args.factor_ref])[0]
    adapter_name = factor.adapter or factor.proposed_adapter
    if adapter_name is None:
        raise ValueError("候选没有已绑定或拟绑定适配器")
    subject = (
        factor.factor_ref
        if factor.adapter is not None
        else f"{factor.factor_id}@{factor.proposed_version}"
    )

    experiment = load_experiment()
    prices = build_tradable_universe(
        load_prices(
            require_pit_membership=False,
            attach_financials=False,
        )
    )
    membership = load_candidate_membership(experiment)
    calculation, context = attach_pit_membership_context(
        prices,
        membership,
        strict=True,
    )
    missing = sorted(set(factor.required_columns) - set(calculation.columns))
    if missing:
        raise ValueError("候选性能输入缺少列: " + ", ".join(missing))
    if calculation.duplicated(["date", "code"]).any():
        raise ValueError("候选性能输入存在重复 date+code")

    started = time.perf_counter()
    values = ADAPTERS[adapter_name](calculation, factor.parameters)
    elapsed = time.perf_counter() - started
    if list(values.columns) != ["date", "code", "value"]:
        raise ValueError("候选适配器必须返回 date/code/value")
    if len(values) != len(calculation):
        raise ValueError("候选适配器不得缩小权威 date+code 矩阵")
    eligible = values.merge(
        membership[["date", "code"]],
        on=["date", "code"],
        how="inner",
        validate="one_to_one",
    )
    passed = elapsed <= args.max_seconds
    evidence: dict[str, Any] = {
        "schema_version": 1,
        "current_factor_ref": factor.factor_ref,
        "subject": subject,
        "adapter": adapter_name,
        "parameters": dict(factor.parameters),
        "parameters_sha256": _sha256(dict(factor.parameters)),
        "max_seconds": float(args.max_seconds),
        "passed": passed,
        "price_rows": int(len(calculation)),
        "price_dates": int(calculation["date"].nunique()),
        "price_codes": int(calculation["code"].nunique()),
        "membership_rows": int(len(eligible)),
        "valid_membership_rows": int(eligible["value"].notna().sum()),
        "context_sha256": context["context_sha256"],
        "output_sha256": _frame_sha256(values),
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    report = {
        **evidence,
        "elapsed_seconds": elapsed,
        "rows_per_second": len(calculation) / max(elapsed, 1e-12),
    }
    output_path, created = write_immutable_evidence_json(
        args.output,
        report,
        runtime_fields=("elapsed_seconds", "rows_per_second"),
    )
    print(
        f"{subject} 性能预算：{'通过' if passed else '失败'}，"
        f"{elapsed:.3f}s / {args.max_seconds:.3f}s，"
        f"evidence_hash={evidence['evidence_hash']}"
    )
    print(f"      {output_path}（{'新建' if created else '复用同哈希证据'}）")
    print("该命令只生成性能证据，不绑定适配器，也不修改正式策略。")
    if not passed:
        raise RuntimeError("候选适配器超过性能预算")


if __name__ == "__main__":
    main()
