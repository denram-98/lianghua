"""把固定发现草案显式导入候选目录；默认只生成计划。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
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
    build_import_bundle,
    load_external_factor_catalog,
)
from quant.ops.run_safety import atomic_write_json


def _arguments() -> argparse.Namespace:
    discovery = RESEARCH_ROOT / "reports" / "candidates" / "discovery"
    parser = argparse.ArgumentParser(
        description="校验发现清单与草案并显式导入隔离候选"
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--inventory",
        type=Path,
        default=discovery / "external_discovery_inventory.json",
    )
    parser.add_argument(
        "--draft",
        type=Path,
        default=discovery / "external_factor_import_draft.yaml",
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
            / "import"
            / "candidate_import_plan.json"
        ),
    )
    parser.add_argument(
        "--application-output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "import"
            / "candidate_import_application.json"
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="显式合并 imported 候选；省略时只生成计划",
    )
    return parser.parse_args()


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"YAML 必须是映射: {path}")
    return dict(payload)


def main() -> None:
    args = _arguments()
    catalog_file_hash = _file_sha256(args.catalog)
    inventory_file_hash = _file_sha256(args.inventory)
    draft_file_hash = _file_sha256(args.draft)
    strategy_before = _file_sha256(args.strategy)
    raw_catalog = _load_yaml(args.catalog)
    inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
    draft = _load_yaml(args.draft)
    if not isinstance(inventory, dict):
        raise ValueError("discovery inventory 必须是 JSON object")
    bundle = build_import_bundle(
        catalog_payload=raw_catalog,
        inventory=inventory,
        draft=draft,
    )
    args.plan_output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(args.plan_output, bundle.report)
    print(
        f"候选导入计划通过：{bundle.report['imported_count']} 个 imported，"
        f"evidence_hash={bundle.report['evidence_hash']}"
    )
    print(f"      {args.plan_output}")
    if not args.apply:
        print("只生成计划；未写目录。确认后需显式追加 --apply。")
        return

    before_catalog = load_external_factor_catalog(args.catalog)
    before_computable = before_catalog.computable_factor_refs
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
        args.application_output: _stage_bytes(
            args.application_output, _json_bytes(application)
        ),
    }
    try:
        staged_catalog = load_external_factor_catalog(staged[args.catalog])
        if staged_catalog.computable_factor_refs != before_computable:
            raise RuntimeError("candidate import changed the computable factor set")
        imported = staged_catalog.selected(bundle.report["imported_factor_refs"])
        if any(
            factor.lifecycle_status != "imported"
            or factor.adapter is not None
            or factor.allowed_in_strategy
            for factor in imported
        ):
            raise RuntimeError("candidate import isolation boundary failed")
        if _file_sha256(args.catalog) != catalog_file_hash:
            raise RuntimeError("catalog changed while candidate import was staged")
        if _file_sha256(args.inventory) != inventory_file_hash:
            raise RuntimeError("inventory changed while candidate import was staged")
        if _file_sha256(args.draft) != draft_file_hash:
            raise RuntimeError("draft changed while candidate import was staged")
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("strategy.yaml changed while candidate import was staged")
        _commit_staged(staged=staged)
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
    if _file_sha256(args.strategy) != strategy_before:
        raise RuntimeError("strategy.yaml changed during candidate import")
    print(
        f"已显式导入 {bundle.report['imported_count']} 个隔离候选；"
        "可计算集合和正式策略均保持不变。"
    )
    print(f"      {args.application_output}")


if __name__ == "__main__":
    main()
