"""从固定 checkout 生成不能直接用于 discovery 的因子级待审包。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

import yaml

try:
    from ._common import REPO_ROOT, RESEARCH_ROOT
    from .apply_candidate_activation import (
        _commit_staged,
        _file_sha256,
        _json_bytes,
        _stage_bytes,
        _yaml_bytes,
    )
except ImportError:
    from _common import REPO_ROOT, RESEARCH_ROOT
    from apply_candidate_activation import (
        _commit_staged,
        _file_sha256,
        _json_bytes,
        _stage_bytes,
        _yaml_bytes,
    )

from quant.factors.external import (
    CandidateSource,
    build_factor_review_packet,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="固定候选公式文件 blob，生成默认未批准的因子审查包",
    )
    parser.add_argument("--source-proposal", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--specification", type=Path, required=True)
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
    parser.add_argument("--proposal-output", type=Path)
    parser.add_argument("--report-output", type=Path)
    return parser.parse_args()


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"YAML 必须是映射: {path}")
    return dict(payload)


def main() -> None:
    args = _arguments()
    source_proposal = _load_yaml(args.source_proposal)
    specification = _load_yaml(args.specification)
    catalog = _load_yaml(args.catalog)
    catalog_before = _file_sha256(args.catalog)
    strategy_before = _file_sha256(args.strategy)

    source_id = str(source_proposal.get("source_id", "")).strip()
    source_payload = source_proposal.get("source")
    if not source_id or not isinstance(source_payload, Mapping):
        raise ValueError("来源提案身份无效")
    proposed_source = CandidateSource.from_mapping(source_id, source_payload)
    sources = catalog.get("sources")
    if not isinstance(sources, Mapping):
        raise ValueError("external factor catalog sources invalid")
    if source_id in sources:
        registered = CandidateSource.from_mapping(source_id, sources[source_id])
        if registered != proposed_source:
            raise ValueError("已登记来源与来源提案不一致")
        registry_state = "registered"
    else:
        same_repository = [
            registered_id
            for registered_id, payload in sources.items()
            if CandidateSource.from_mapping(
                str(registered_id), payload
            ).repository == proposed_source.repository
        ]
        if same_repository:
            raise ValueError("来源仓库已用其他 source_id 登记")
        registry_state = "unregistered"

    packet = build_factor_review_packet(
        args.checkout,
        source_proposal=source_proposal,
        specification=specification,
        catalog_sha256=catalog_before,
        strategy_sha256=strategy_before,
        source_registry_state=registry_state,
    )
    output_root = (
        RESEARCH_ROOT
        / "reports"
        / "candidates"
        / "sources"
        / "review"
    )
    proposal_path = args.proposal_output or (
        output_root / f"{source_id}.factor_review.proposal.yaml"
    )
    report_path = args.report_output or (
        output_root / f"{source_id}.factor_review.review.json"
    )
    for path in (proposal_path, report_path):
        if path.exists():
            raise ValueError(f"因子审查包目标已存在，拒绝覆盖: {path}")

    staged = {
        proposal_path: _stage_bytes(
            proposal_path,
            _yaml_bytes(packet.proposal),
        ),
        report_path: _stage_bytes(
            report_path,
            _json_bytes(packet.report),
        ),
    }

    def validate_packet() -> None:
        if _load_yaml(proposal_path) != packet.proposal:
            raise RuntimeError("committed factor review proposal changed")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if report != packet.report:
            raise RuntimeError("committed factor review report changed")
        if _file_sha256(args.catalog) != catalog_before:
            raise RuntimeError("factor review changed external factor catalog")
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("factor review changed strategy.yaml")

    try:
        _commit_staged(staged=staged, post_commit=validate_packet)
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)

    print(
        f"因子待审包已生成：{source_id}@{proposed_source.commit[:12]}，"
        f"候选={packet.report['candidate_count']}，"
        f"evidence_hash={packet.report['evidence_hash']}"
    )
    print(f"      {proposal_path}")
    print(f"      {report_path}")
    print(
        "当前 review.decision=pending、discovery_authorized=false；"
        "该提案结构不能直接交给 candidate_discover。"
    )


if __name__ == "__main__":
    main()
