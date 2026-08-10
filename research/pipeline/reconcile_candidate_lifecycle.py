"""用冻结 Candidate Bench 显式对账候选生命周期；默认只生成计划。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import yaml

try:
    from ._common import REPO_ROOT, RESEARCH_ROOT
    from .apply_candidate_activation import (
        _commit_staged,
        _file_sha256,
        _json_bytes,
        _payload_sha256,
        _stage_bytes,
        _yaml_bytes,
    )
except ImportError:
    from _common import REPO_ROOT, RESEARCH_ROOT
    from apply_candidate_activation import (
        _commit_staged,
        _file_sha256,
        _json_bytes,
        _payload_sha256,
        _stage_bytes,
        _yaml_bytes,
    )

from quant.factors.external import (
    build_lifecycle_catalog_payload,
    evaluate_lifecycle_evidence,
    load_external_factor_catalog,
)
from quant.ops.run_safety import atomic_write_json


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="用冻结 Bench 证据对账候选生命周期，最高到 admission_evaluated"
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--bench-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "bench",
    )
    parser.add_argument(
        "--strategy",
        type=Path,
        default=REPO_ROOT / "config" / "strategy.yaml",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "lifecycle"
            / "lifecycle_reconciliation.json"
        ),
    )
    parser.add_argument(
        "--application-output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "lifecycle"
            / "lifecycle_application.json"
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="显式写入生命周期；省略时只生成对账计划",
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    catalog = load_external_factor_catalog(args.catalog)
    evidence = evaluate_lifecycle_evidence(
        catalog=catalog,
        bench_dir=args.bench_dir,
        repo_root=args.repo_root,
        strategy_path=args.strategy,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(args.output, evidence.report)
    transitions = sum(
        bool(row["transition_required"])
        for row in evidence.report["factors"]
    )
    print(
        f"生命周期对账：{'通过' if evidence.eligible else '阻断'}，"
        f"待更新 {transitions} 个，"
        f"evidence_hash={evidence.report['evidence_hash']}"
    )
    print(f"      {args.output}")
    if not evidence.eligible:
        raise RuntimeError("生命周期证据阻断: " + ", ".join(evidence.blockers))
    if not args.apply:
        print("只生成计划；未写目录。确认后需显式追加 --apply。")
        return

    raw = yaml.safe_load(args.catalog.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("外部候选目录必须是 YAML mapping")
    updated = build_lifecycle_catalog_payload(
        catalog_payload=raw,
        evidence_report=evidence.report,
    )
    strategy_before = _file_sha256(args.strategy)
    catalog_before = _file_sha256(args.catalog)
    application = dict(evidence.report)
    application["plan_evidence_hash"] = application.pop("evidence_hash")
    application.update(
        {
            "applied": True,
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "applied_transitions": transitions,
            "strategy_sha256_before": strategy_before,
            "strategy_sha256_after": strategy_before,
        }
    )
    application["evidence_hash"] = _payload_sha256(application)
    if transitions == 0:
        atomic_write_json(args.application_output, application)
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("strategy.yaml changed during lifecycle no-op")
        print(
            "目录已经与冻结 Bench 一致；未重写目录，也没有产生 promoted。"
        )
        print(f"      {args.application_output}")
        return
    staged = {
        args.catalog: _stage_bytes(args.catalog, _yaml_bytes(updated)),
        args.application_output: _stage_bytes(
            args.application_output, _json_bytes(application)
        ),
    }
    try:
        staged_catalog = load_external_factor_catalog(staged[args.catalog])
        factor_refs = tuple(
            row["factor_ref"] for row in evidence.report["factors"]
        )
        if (
            staged_catalog.build_zoo(factor_refs).snapshot()["zoo_hash"]
            != evidence.report["candidate_zoo_hash"]
        ):
            raise RuntimeError("candidate zoo changed during lifecycle staging")
        if _file_sha256(args.catalog) != catalog_before:
            raise RuntimeError("catalog changed while lifecycle was staged")
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("strategy.yaml changed while lifecycle was staged")
        _commit_staged(staged=staged)
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
    if _file_sha256(args.strategy) != strategy_before:
        raise RuntimeError("strategy.yaml changed during lifecycle application")
    print(
        f"生命周期已显式对账：更新 {transitions} 个；"
        "没有产生 promoted，正式策略 SHA-256 保持不变。"
    )
    print(f"      {args.application_output}")


if __name__ == "__main__":
    main()
