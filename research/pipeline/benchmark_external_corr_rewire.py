"""用可信完整行情评估 corr_rewire 本地实现的性能预算。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time
from typing import Any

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

from quant.factors.external.context import attach_pit_membership_context
from quant.factors.external.corr_rewire import academic_corr_rewire
from quant.ops.run_safety import atomic_write_json

PARAMETERS = {
    "event_window": 20,
    "calm_window": 120,
    "min_coverage": 0.9,
    "min_peers": 2,
}
PARAMETERS_SHA256 = (
    "962c5bfffaf4c13be2d03d1890d8507ec98383dca8f728c6e0e6c885bbb27ac2"
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="真实 PIT 数据上的 corr_rewire 性能预算",
    )
    parser.add_argument("--max-seconds", type=float, default=30.0)
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "performance"
            / "corr_rewire_performance.json"
        ),
    )
    return parser.parse_args()


def _sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def main() -> None:
    args = _arguments()
    if args.max_seconds <= 0:
        raise ValueError("max-seconds 必须为正数")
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
    started = time.perf_counter()
    values = academic_corr_rewire(calculation, PARAMETERS)
    elapsed = time.perf_counter() - started
    eligible = values.merge(
        membership[["date", "code"]],
        on=["date", "code"],
        how="inner",
        validate="one_to_one",
    )
    passed = elapsed <= args.max_seconds
    evidence: dict[str, Any] = {
        "schema_version": 1,
        "subject": "external_vibe_corr_rewire_stability@1.0.0",
        "parameters": PARAMETERS,
        "parameters_sha256": PARAMETERS_SHA256,
        "max_seconds": float(args.max_seconds),
        "passed": passed,
        "price_rows": int(len(calculation)),
        "price_dates": int(calculation["date"].nunique()),
        "price_codes": int(calculation["code"].nunique()),
        "membership_rows": int(len(eligible)),
        "valid_membership_rows": int(eligible["value"].notna().sum()),
        "context_sha256": context["context_sha256"],
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    report = {
        **evidence,
        "elapsed_seconds": elapsed,
        "rows_per_second": len(calculation) / elapsed,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(args.output, report)
    print(
        f"corr_rewire 性能预算：{'通过' if passed else '失败'}，"
        f"{elapsed:.3f}s / {args.max_seconds:.3f}s，"
        f"evidence_hash={evidence['evidence_hash']}"
    )
    print(f"      {args.output}")
    if not passed:
        raise RuntimeError("corr_rewire 超过真实性能预算")


if __name__ == "__main__":
    main()
