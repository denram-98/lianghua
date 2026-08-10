"""核验外部候选主来源或二级归属的固定 Git checkout。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

try:
    from ._common import RESEARCH_ROOT
except ImportError:
    from _common import RESEARCH_ROOT

from quant.factors.external import (
    load_external_factor_catalog,
    verify_attribution_checkout,
    verify_source_checkout,
    write_immutable_evidence_json,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="核验外部来源 checkout 的 origin、commit、许可证和证据 blob",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--source-checkout",
        action="append",
        default=[],
        metavar="SOURCE_ID=PATH",
    )
    parser.add_argument(
        "--attribution-checkout",
        action="append",
        default=[],
        metavar="ATTRIBUTION_NAME=PATH",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "provenance"
            / "provenance_audit.json"
        ),
    )
    return parser.parse_args()


def _pairs(values: list[str], *, option: str) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for value in values:
        name, separator, raw_path = value.partition("=")
        if not separator or not name.strip() or not raw_path.strip():
            raise ValueError(f"{option} 必须使用 NAME=PATH")
        key = name.strip()
        if key in result:
            raise ValueError(f"{option} 重复名称: {key}")
        result[key] = Path(raw_path.strip())
    return result


def _sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def main() -> None:
    args = _arguments()
    source_paths = _pairs(
        args.source_checkout,
        option="--source-checkout",
    )
    attribution_paths = _pairs(
        args.attribution_checkout,
        option="--attribution-checkout",
    )
    if not source_paths and not attribution_paths:
        raise ValueError("至少提供一个来源 checkout")

    catalog = load_external_factor_catalog(args.catalog)
    attributions = {}
    for factor in catalog.factors:
        for attribution in factor.secondary_attributions:
            existing = attributions.get(attribution.name)
            if existing is not None and existing != attribution:
                raise ValueError(
                    f"二级来源名称对应多个定义: {attribution.name}"
                )
            attributions[attribution.name] = attribution

    checks: list[dict[str, Any]] = []
    runtime_paths: dict[str, str] = {}
    for source_id, checkout in sorted(source_paths.items()):
        try:
            source = catalog.sources[source_id]
        except KeyError:
            raise KeyError(f"目录不存在主来源: {source_id}") from None
        verified = verify_source_checkout(checkout, source=source)
        runtime_paths[f"source:{source_id}"] = verified.pop("checkout")
        checks.append({"kind": "source", "name": source_id, **verified})

    for name, checkout in sorted(attribution_paths.items()):
        try:
            attribution = attributions[name]
        except KeyError:
            raise KeyError(f"目录不存在二级来源: {name}") from None
        verified = verify_attribution_checkout(
            checkout,
            attribution=attribution,
        )
        runtime_paths[f"attribution:{name}"] = verified.pop("checkout")
        checks.append({"kind": "attribution", "name": name, **verified})

    evidence: dict[str, Any] = {
        "schema_version": 1,
        "catalog_hash": catalog.snapshot()["catalog_hash"],
        "checks": checks,
        "all_verified": all(row["verified"] for row in checks),
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    report = {**evidence, "runtime_checkout_paths": runtime_paths}
    output_path, created = write_immutable_evidence_json(
        args.output,
        report,
        runtime_fields=("runtime_checkout_paths",),
    )
    print(
        f"来源审计通过：{len(checks)} 项，"
        f"evidence_hash={evidence['evidence_hash']}"
    )
    print(f"      {output_path}（{'新建' if created else '复用同哈希证据'}）")


if __name__ == "__main__":
    main()
