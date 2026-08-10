"""把已签字的因子审查提案转换为可供 discovery 使用的固定清单。"""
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
    finalize_factor_review_manifest,
    load_external_factor_catalog,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="核验唯一人工 review 变更并生成正式因子发现清单",
    )
    parser.add_argument("--prepared-proposal", type=Path, required=True)
    parser.add_argument("--preparation-report", type=Path, required=True)
    parser.add_argument("--reviewed-proposal", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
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
    parser.add_argument("--manifest-output", type=Path)
    parser.add_argument("--report-output", type=Path)
    return parser.parse_args()


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"YAML 必须是映射: {path}")
    return dict(payload)


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"JSON 必须是映射: {path}")
    return dict(payload)


def main() -> None:
    args = _arguments()
    prepared = _load_yaml(args.prepared_proposal)
    preparation_report = _load_json(args.preparation_report)
    reviewed = _load_yaml(args.reviewed_proposal)
    source_id = str(prepared.get("source_id", "")).strip()
    if not source_id:
        raise ValueError("prepared factor review source_id is missing")
    catalog_before = _file_sha256(args.catalog)
    strategy_before = _file_sha256(args.strategy)
    catalog = load_external_factor_catalog(args.catalog)
    try:
        source = catalog.sources[source_id]
    except KeyError:
        raise ValueError(
            f"因子审查来源尚未登记，不能 finalization: {source_id}"
        ) from None

    finalization = finalize_factor_review_manifest(
        args.checkout,
        source=source,
        prepared_proposal=prepared,
        preparation_report=preparation_report,
        reviewed_proposal=reviewed,
        catalog_sha256=catalog_before,
        strategy_sha256=strategy_before,
        source_registered=True,
    )
    output_root = (
        RESEARCH_ROOT
        / "reports"
        / "candidates"
        / "sources"
        / "review"
    )
    manifest_path = args.manifest_output or (
        output_root / f"{source_id}.factor_review.manifest.yaml"
    )
    report_path = args.report_output or (
        output_root / f"{source_id}.factor_review.finalization.json"
    )
    for path in (manifest_path, report_path):
        if path.exists():
            raise ValueError(f"因子审查 finalization 目标已存在，拒绝覆盖: {path}")

    staged = {
        manifest_path: _stage_bytes(
            manifest_path,
            _yaml_bytes(finalization.manifest),
        ),
        report_path: _stage_bytes(
            report_path,
            _json_bytes(finalization.report),
        ),
    }

    def validate_outputs() -> None:
        if _load_yaml(manifest_path) != finalization.manifest:
            raise RuntimeError("committed factor review manifest changed")
        if _load_json(report_path) != finalization.report:
            raise RuntimeError("committed factor review finalization changed")
        if _file_sha256(args.catalog) != catalog_before:
            raise RuntimeError("factor review finalization changed catalog")
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("factor review finalization changed strategy")

    try:
        _commit_staged(staged=staged, post_commit=validate_outputs)
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)

    print(
        f"因子审查清单已 finalization：{source_id}@{source.commit[:12]}，"
        f"候选={finalization.report['candidate_count']}，"
        f"evidence_hash={finalization.report['evidence_hash']}"
    )
    print(f"      {manifest_path}")
    print(f"      {report_path}")
    print(
        "只授权该固定 manifest 进入后续 candidate_discover；"
        "本命令没有执行发现、导入、计算、晋升或策略修改。"
    )


if __name__ == "__main__":
    main()
