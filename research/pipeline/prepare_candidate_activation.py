"""生成 imported→computable 的只读技术 readiness 报告。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

try:
    from ._common import RESEARCH_ROOT
except ImportError:
    from _common import RESEARCH_ROOT

from quant.factors.external import (
    evaluate_computable_activation_readiness,
    load_external_factor_catalog,
)
from quant.factors.external.evidence import write_immutable_evidence_json
from quant.research import load_hypothesis_registry


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="只读核验 imported 候选的 computable 激活准备状态",
    )
    parser.add_argument("--factor-ref", required=True)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--pending-hypotheses",
        type=Path,
        required=True,
        help="待激活候选专用的非空假设登记文件",
    )
    parser.add_argument(
        "--provenance-report",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "provenance"
            / "provenance_audit.json"
        ),
    )
    parser.add_argument(
        "--formula-report",
        type=Path,
        required=True,
        help="candidate_formula_verify 生成的不可变公式证据",
    )
    parser.add_argument(
        "--performance-report",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "performance"
            / "corr_rewire_performance.json"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="默认按 factor_ref 写入因子级不可变 readiness 文件",
    )
    return parser.parse_args()


def _default_output_path(factor_ref: str) -> Path:
    safe_ref = re.sub(
        r"[^A-Za-z0-9._-]+",
        "_",
        str(factor_ref).replace("@", "__"),
    ).strip("._")
    if not safe_ref:
        raise ValueError("factor_ref cannot produce an evidence filename")
    return (
        RESEARCH_ROOT
        / "reports"
        / "candidates"
        / "activation"
        / f"{safe_ref}.readiness.json"
    )


def main() -> None:
    args = _arguments()
    catalog = load_external_factor_catalog(args.catalog)
    pending = load_hypothesis_registry(args.pending_hypotheses)
    provenance = json.loads(
        args.provenance_report.read_text(encoding="utf-8")
    )
    performance = json.loads(
        args.performance_report.read_text(encoding="utf-8")
    )
    formula = json.loads(args.formula_report.read_text(encoding="utf-8"))
    report = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=args.factor_ref,
        provenance_report=provenance,
        formula_report=formula,
        performance_report=performance,
        pending_hypotheses=pending,
    )
    output = args.output or _default_output_path(args.factor_ref)
    output, created = write_immutable_evidence_json(output, report)
    print(
        f"computable 技术准备："
        f"{'通过' if report['technical_ready'] else '未通过'}，"
        f"evidence_hash={report['evidence_hash']}"
    )
    print(f"      {output}（{'新建' if created else '同哈希复用'}）")
    print("该报告不构成批准，也不会绑定适配器或修改策略。")


if __name__ == "__main__":
    main()
