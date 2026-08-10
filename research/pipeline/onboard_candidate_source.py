"""显式登记新的合规外部来源；不发现或导入任何因子。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any, Mapping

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
    CandidateSource,
    build_source_onboarding_bundle,
    load_external_factor_catalog,
    verify_source_checkout,
)
from quant.ops.run_safety import atomic_write_json


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="核验固定 checkout、许可证人工审查和 NOTICE 后登记新来源"
    )
    parser.add_argument("--proposal", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--notice-file", type=Path, required=True)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--strategy",
        type=Path,
        default=REPO_ROOT / "config" / "strategy.yaml",
    )
    parser.add_argument(
        "--plan-output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "sources"
            / "source_onboarding_plan.json"
        ),
    )
    parser.add_argument(
        "--application-output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "sources"
            / "source_onboarding_application.json"
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="显式登记来源；省略时只生成计划",
    )
    return parser.parse_args()


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"YAML 必须是映射: {path}")
    return dict(payload)


def main() -> None:
    args = _arguments()
    raw_catalog = _load_yaml(args.catalog)
    proposal = _load_yaml(args.proposal)
    raw_source = proposal.get("source")
    if not isinstance(raw_source, Mapping):
        raise ValueError("source proposal source must be a mapping")
    source = CandidateSource.from_mapping(
        str(proposal.get("source_id", "")), raw_source
    )
    notice_bytes = args.notice_file.read_bytes()
    if not notice_bytes.strip():
        raise ValueError("NOTICE 文件不能为空")
    notice_sha256 = hashlib.sha256(notice_bytes).hexdigest()
    checkout_report = verify_source_checkout(args.checkout, source=source)
    bundle = build_source_onboarding_bundle(
        catalog_payload=raw_catalog,
        proposal=proposal,
        checkout_report=checkout_report,
        notice_sha256=notice_sha256,
    )
    target_notice = (args.catalog.parent / source.notice_path).resolve()
    catalog_root = args.catalog.parent.resolve()
    if catalog_root not in target_notice.parents:
        raise ValueError("NOTICE 目标路径越界")
    if target_notice.exists():
        raise ValueError(f"NOTICE 目标已存在，拒绝覆盖: {target_notice}")

    args.plan_output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(args.plan_output, bundle.report)
    print(
        f"来源准入计划通过：{source.source_id}@{source.commit[:12]}，"
        f"evidence_hash={bundle.report['evidence_hash']}"
    )
    print(f"      {args.plan_output}")
    if not args.apply:
        print("只生成计划；未登记来源。确认后需显式追加 --apply。")
        return

    before_catalog = load_external_factor_catalog(args.catalog)
    factor_refs_before = before_catalog.factor_refs
    computable_before = before_catalog.computable_factor_refs
    catalog_file_hash = _file_sha256(args.catalog)
    proposal_file_hash = _file_sha256(args.proposal)
    notice_file_hash = _file_sha256(args.notice_file)
    strategy_before = _file_sha256(args.strategy)
    application = dict(bundle.report)
    application["plan_evidence_hash"] = application.pop("evidence_hash")
    application.update(
        {
            "applied": True,
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "strategy_sha256_before": strategy_before,
            "strategy_sha256_after": strategy_before,
        }
    )
    application["evidence_hash"] = _payload_sha256(application)
    staged = {
        args.catalog: _stage_bytes(
            args.catalog, _yaml_bytes(bundle.catalog_payload)
        ),
        target_notice: _stage_bytes(target_notice, notice_bytes),
        args.application_output: _stage_bytes(
            args.application_output, _json_bytes(application)
        ),
    }

    def validate_committed_source() -> None:
        committed = load_external_factor_catalog(args.catalog)
        if committed.factor_refs != factor_refs_before:
            raise RuntimeError("source onboarding changed candidate factors")
        if committed.computable_factor_refs != computable_before:
            raise RuntimeError("source onboarding changed computable factors")
        if committed.sources[source.source_id] != source:
            raise RuntimeError("committed source does not match proposal")
        verify_source_checkout(args.checkout, source=source)

    try:
        if _file_sha256(args.catalog) != catalog_file_hash:
            raise RuntimeError("catalog changed while source onboarding was staged")
        if _file_sha256(args.proposal) != proposal_file_hash:
            raise RuntimeError("proposal changed while source onboarding was staged")
        if _file_sha256(args.notice_file) != notice_file_hash:
            raise RuntimeError("NOTICE changed while source onboarding was staged")
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("strategy.yaml changed while source onboarding was staged")
        _commit_staged(
            staged=staged,
            post_commit=validate_committed_source,
        )
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
    if _file_sha256(args.strategy) != strategy_before:
        raise RuntimeError("strategy.yaml changed during source onboarding")
    print(
        f"已登记来源 {source.source_id}；因子数量和正式策略均保持不变。"
    )
    print(f"      {args.application_output}")


if __name__ == "__main__":
    main()
