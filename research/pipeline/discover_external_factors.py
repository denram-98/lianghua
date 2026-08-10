"""从固定 Vibe-Trading checkout 发现候选并生成不可执行导入草案。"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

try:
    from ._common import RESEARCH_ROOT
except ImportError:
    from _common import RESEARCH_ROOT

from quant.factors.external import load_external_factor_catalog
from quant.factors.external.discovery import (
    build_import_draft,
    discover_review_manifest,
    discover_vibe_trading,
    write_discovery,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="安全扫描固定上游 checkout，不执行上游因子代码",
    )
    parser.add_argument(
        "--checkout",
        type=Path,
        required=True,
        help="已检出目录；HEAD 必须与外部目录固定 commit 完全一致",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--source-id",
        default="vibe_trading",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        help="任意已登记来源的人工审查清单；提供时不使用 Vibe 目录扫描器",
    )
    parser.add_argument(
        "--select",
        action="append",
        dest="selected_ids",
        help="为指定 upstream id 生成导入草案；可重复使用",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "discovery",
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    catalog = load_external_factor_catalog(args.catalog)
    try:
        source = catalog.sources[args.source_id]
    except KeyError:
        raise KeyError(f"目录不存在来源: {args.source_id}") from None
    if args.manifest is None:
        inventory = discover_vibe_trading(args.checkout, source=source)
    else:
        manifest = yaml.safe_load(args.manifest.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("外部因子审查清单必须是 YAML mapping")
        inventory = discover_review_manifest(
            args.checkout,
            source=source,
            manifest=manifest,
        )
    draft = (
        build_import_draft(
            inventory,
            upstream_ids=args.selected_ids,
        )
        if args.selected_ids
        else None
    )
    paths = write_discovery(
        args.output_dir,
        inventory=inventory,
        draft=draft,
    )
    print(
        f"发现 {inventory['factor_count']} 个上游因子；"
        f"模式={inventory.get('discovery_mode', 'vibe_ast')}；"
        "未执行任何上游代码。"
    )
    for path in paths:
        print(f"      {path}")
    if draft is not None:
        print("导入草案不可执行，必须完成人工复核和本地适配。")


if __name__ == "__main__":
    main()
