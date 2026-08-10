"""复核候选证据并记录人工晋升决策；永不修改正式策略。"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

try:
    from ._common import REPO_ROOT, RESEARCH_ROOT
except ImportError:
    from _common import REPO_ROOT, RESEARCH_ROOT

from quant.factors.external import load_external_factor_catalog
from quant.factors.external.promotion import (
    evaluate_promotion_evidence,
    write_promotion_decision,
)


def _safe_component(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("._")
    return result or "unknown"


def _output_paths(
    output_dir: Path,
    *,
    factor_ref: str,
    bench_run_id: str,
) -> tuple[Path, Path]:
    safe_factor = _safe_component(factor_ref.replace("@", "__"))
    safe_run = _safe_component(bench_run_id)
    basename = f"{safe_factor}__{safe_run}"
    return (
        output_dir / f"{basename}.evidence.json",
        output_dir / f"{basename}.decision.json",
    )


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="评估候选晋升证据并记录明确人工决策",
    )
    parser.add_argument("--factor-ref", required=True)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--bench-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "bench",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "promotion",
    )
    parser.add_argument(
        "--decision",
        choices=("approve", "reject"),
        help="可选；只有明确给出时才写人工决策记录",
    )
    parser.add_argument("--decided-by")
    parser.add_argument("--rationale")
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    catalog = load_external_factor_catalog(args.catalog)
    evidence = evaluate_promotion_evidence(
        factor_ref=args.factor_ref,
        catalog=catalog,
        bench_dir=args.bench_dir,
        repo_root=REPO_ROOT,
        strategy_path=REPO_ROOT / "config" / "strategy.yaml",
    )
    evidence_path_target, decision_path_target = _output_paths(
        args.output_dir,
        factor_ref=args.factor_ref,
        bench_run_id=str(
            evidence.report.get("candidate_bench_run_id", "")
        ),
    )
    if args.decision is not None and (
        not args.decided_by or not args.rationale
    ):
        raise ValueError(
            "记录决策必须同时提供 --decided-by 和 --rationale"
        )
    if args.decision is not None and decision_path_target.exists():
        raise ValueError(
            f"该 Bench run 的人工晋升决策已存在，拒绝覆盖: "
            f"{decision_path_target}"
        )
    evidence_path = evidence.write(
        evidence_path_target
    )
    print(f"晋升证据: {evidence_path}")
    print(f"是否具备人工决策条件: {evidence.eligible}")
    if evidence.blockers:
        print("阻断项: " + ", ".join(evidence.blockers))
    if args.decision is None:
        return
    decision_path = write_promotion_decision(
        decision_path_target,
        evidence=evidence,
        decision=args.decision,
        decided_by=args.decided_by,
        rationale=args.rationale,
    )
    print(f"人工决策: {decision_path}")
    print("正式策略未修改；如批准，下一步仍须单独人工修改并完整回归。")


if __name__ == "__main__":
    main()
