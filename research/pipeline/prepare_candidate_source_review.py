"""从干净 Git checkout 生成默认未批准的新来源审查包。"""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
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
    build_source_review_packet,
    inspect_source_checkout,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="提取固定 commit/LICENSE blob 并生成未批准来源提案",
    )
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--license-name", required=True)
    parser.add_argument("--license-path", default="LICENSE")
    parser.add_argument("--notice-file", type=Path, required=True)
    parser.add_argument(
        "--notice-path",
        help="未来目录内路径；默认 notices/<source-id>.md",
    )
    parser.add_argument(
        "--observed-at",
        default=date.today().isoformat(),
        help="来源观察日期 YYYY-MM-DD",
    )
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
    notice_bytes = args.notice_file.read_bytes()
    if not notice_bytes.strip():
        raise ValueError("NOTICE 草案不能为空")
    catalog_payload = _load_yaml(args.catalog)
    catalog_before = _file_sha256(args.catalog)
    strategy_before = _file_sha256(args.strategy)
    checkout = inspect_source_checkout(
        args.checkout,
        license_path=args.license_path,
    )
    notice_path = args.notice_path or f"notices/{args.source_id}.md"
    packet = build_source_review_packet(
        catalog_payload=catalog_payload,
        source_id=args.source_id,
        license_name=args.license_name,
        notice_path=notice_path,
        notice_sha256=hashlib.sha256(notice_bytes).hexdigest(),
        observed_at=args.observed_at,
        checkout_report=checkout,
        strategy_sha256=strategy_before,
    )
    output_root = (
        RESEARCH_ROOT
        / "reports"
        / "candidates"
        / "sources"
        / "review"
    )
    proposal_path = args.proposal_output or (
        output_root / f"{packet.source.source_id}.proposal.yaml"
    )
    report_path = args.report_output or (
        output_root / f"{packet.source.source_id}.review.json"
    )
    for path in (proposal_path, report_path):
        if path.exists():
            raise ValueError(f"审查包目标已存在，拒绝覆盖: {path}")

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

    def validate_review_packet() -> None:
        proposal = _load_yaml(proposal_path)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if proposal != packet.proposal or report != packet.report:
            raise RuntimeError("committed source review packet changed")
        if _file_sha256(args.catalog) != catalog_before:
            raise RuntimeError("source review changed external factor catalog")
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("source review changed strategy.yaml")

    try:
        _commit_staged(
            staged=staged,
            post_commit=validate_review_packet,
        )
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)

    print(
        f"来源审查包已生成：{packet.source.source_id}@"
        f"{packet.source.commit[:12]}，"
        f"evidence_hash={packet.report['evidence_hash']}"
    )
    print(f"      {proposal_path}")
    print(f"      {report_path}")
    print(
        "当前 decision=pending、onboarding_authorized=false；"
        "人工审查并补齐批准字段后，仍需另行运行 candidate_source。"
    )


if __name__ == "__main__":
    main()
