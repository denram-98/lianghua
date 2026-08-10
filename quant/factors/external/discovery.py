"""从固定上游 checkout 安全发现候选元数据，不导入或执行上游代码。"""
from __future__ import annotations

import ast
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from typing import Any, Iterable

import pandas as pd
import yaml

from quant.ops.run_safety import atomic_write_csv, atomic_write_json

from .catalog import (
    CANDIDATE_CATALOG_SCHEMA_VERSION,
    CandidateAttribution,
    CandidateFactor,
    CandidateSource,
)

DISCOVERY_SCHEMA_VERSION = 1
REVIEW_MANIFEST_SCHEMA_VERSION = 1
_SAFE_ID = re.compile(r"[^a-z0-9_]+")


def _git(checkout: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(checkout), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout.strip()


def _normalise_repository(value: str) -> str:
    result = str(value).strip().rstrip("/")
    if result.startswith("git@github.com:"):
        result = "https://github.com/" + result.removeprefix(
            "git@github.com:"
        )
    return result.removesuffix(".git")


def _string_list(value: Any, *, field: str, path: Path) -> list[str]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{path} {field} 必须是字符串列表")
    result = [str(item).strip() for item in value]
    if not result or any(not item for item in result):
        raise ValueError(f"{path} {field} 不得为空")
    return result


def _json_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _literal_alpha_meta(path: Path) -> dict[str, Any] | None:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
        )
        if not any(
            isinstance(target, ast.Name)
            and target.id == "__alpha_meta__"
            for target in targets
        ):
            continue
        value = ast.literal_eval(node.value)
        if not isinstance(value, dict):
            raise ValueError(f"{path} __alpha_meta__ 必须是字典字面量")
        return value
    return None


def _verify_fixed_checkout(
    checkout: str | Path,
    *,
    repository: str,
    commit: str,
    license_path: str,
    license_blob_sha: str,
    evidence_path: str | None = None,
    evidence_blob_sha: str | None = None,
) -> dict[str, Any]:
    """验证 checkout 的 origin、HEAD、清洁度和固定 blob。"""
    root = Path(checkout).resolve()
    if not (root / ".git").exists():
        raise ValueError(f"不是 Git checkout: {root}")
    actual_commit = _git(root, "rev-parse", "HEAD").lower()
    if actual_commit != commit:
        raise ValueError(
            "上游 checkout commit 不匹配: "
            f"expected={commit}, actual={actual_commit}"
        )
    origin = _normalise_repository(_git(root, "remote", "get-url", "origin"))
    if origin != _normalise_repository(repository):
        raise ValueError(
            f"上游 checkout origin 不匹配: expected={repository}, "
            f"actual={origin}"
        )
    dirty = _git(root, "status", "--porcelain", "--untracked-files=all")
    if dirty:
        raise ValueError("上游 checkout 必须干净，拒绝读取未固定的工作区内容")
    actual_license_blob = _git(
        root,
        "rev-parse",
        f"{commit}:{license_path}",
    ).lower()
    if actual_license_blob != license_blob_sha:
        raise ValueError(
            "上游许可证 blob 与目录不匹配: "
            f"expected={license_blob_sha}, actual={actual_license_blob}"
        )
    actual_evidence_blob = None
    if evidence_path is not None:
        actual_evidence_blob = _git(
            root,
            "rev-parse",
            f"{commit}:{evidence_path}",
        ).lower()
        if actual_evidence_blob != evidence_blob_sha:
            raise ValueError(
                "上游证据文件 blob 与目录不匹配: "
                f"expected={evidence_blob_sha}, actual={actual_evidence_blob}"
            )
    return {
        "checkout": str(root),
        "repository": repository,
        "commit": actual_commit,
        "origin": origin,
        "clean": True,
        "license_path": license_path,
        "license_blob_sha": actual_license_blob,
        "evidence_path": evidence_path,
        "evidence_blob_sha": actual_evidence_blob,
        "verified": True,
    }


def verify_source_checkout(
    checkout: str | Path,
    *,
    source: CandidateSource,
) -> dict[str, Any]:
    report = _verify_fixed_checkout(
        checkout,
        repository=source.repository,
        commit=source.commit,
        license_path=source.license_path,
        license_blob_sha=source.license_blob_sha,
    )
    report["notice_path"] = source.notice_path
    report["notice_sha256"] = source.notice_sha256
    return report


def verify_attribution_checkout(
    checkout: str | Path,
    *,
    attribution: CandidateAttribution,
) -> dict[str, Any]:
    return _verify_fixed_checkout(
        checkout,
        repository=attribution.repository,
        commit=attribution.commit,
        license_path=attribution.license_path,
        license_blob_sha=attribution.license_blob_sha,
        evidence_path=attribution.path,
        evidence_blob_sha=attribution.blob_sha,
    )


def discover_vibe_trading(
    checkout: str | Path,
    *,
    source: CandidateSource,
) -> dict[str, Any]:
    """扫描固定 commit 的 Alpha Zoo；只用 AST 读取字面量元数据。"""
    root = Path(checkout).resolve()
    verify_source_checkout(root, source=source)

    zoo_root = root / "agent" / "src" / "factors" / "zoo"
    if not zoo_root.is_dir():
        raise ValueError(f"缺少 Vibe-Trading Alpha Zoo: {zoo_root}")
    rows: list[dict[str, Any]] = []
    for path in sorted(zoo_root.rglob("*.py")):
        metadata = _literal_alpha_meta(path)
        if metadata is None:
            continue
        required = {
            "id",
            "theme",
            "formula_latex",
            "columns_required",
            "frequency",
            "min_warmup_bars",
        }
        missing = sorted(required - set(metadata))
        if missing:
            raise ValueError(
                f"{path} __alpha_meta__ 缺少: {', '.join(missing)}"
            )
        upstream_id = str(metadata["id"]).strip()
        formula = str(metadata["formula_latex"]).strip()
        if not upstream_id or not formula:
            raise ValueError(f"{path} id/formula_latex 不得为空")
        themes = _string_list(metadata["theme"], field="theme", path=path)
        columns = _string_list(
            metadata["columns_required"],
            field="columns_required",
            path=path,
        )
        frequency = _string_list(
            metadata["frequency"],
            field="frequency",
            path=path,
        )
        warmup = int(metadata["min_warmup_bars"])
        if warmup < 0:
            raise ValueError(f"{path} min_warmup_bars 不能为负数")
        relative = path.relative_to(root).as_posix()
        blob = _git(root, "rev-parse", f"{source.commit}:{relative}")
        if not re.fullmatch(r"[0-9a-f]{40}", blob):
            raise ValueError(f"无法固定上游因子 blob: {relative}")
        rows.append(
            {
                "source_id": source.source_id,
                "source_commit": source.commit,
                "upstream_id": upstream_id,
                "zoo": path.parent.name,
                "upstream_path": relative,
                "upstream_blob_sha": blob,
                "nickname": str(metadata.get("nickname", "")),
                "themes": themes,
                "formula_latex": formula,
                "columns_required": columns,
                "frequency": frequency,
                "min_warmup_bars": warmup,
                "requires_sector": bool(
                    metadata.get("requires_sector", False)
                ),
                "notes": str(metadata.get("notes", "")),
            }
        )
    ids = [row["upstream_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("上游发现结果存在重复 alpha id")
    payload: dict[str, Any] = {
        "schema_version": DISCOVERY_SCHEMA_VERSION,
        "source": {
            **source.metadata(),
        },
        "factor_count": len(rows),
        "factors": rows,
        "upstream_code_executed": False,
    }
    payload["inventory_hash"] = _json_hash(payload)
    return payload


def discover_review_manifest(
    checkout: str | Path,
    *,
    source: CandidateSource,
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """用人工审查清单发现任意仓库因子；只核验 Git blob，不执行代码。"""
    root = Path(checkout).resolve()
    verify_source_checkout(root, source=source)
    if manifest.get("schema_version") != REVIEW_MANIFEST_SCHEMA_VERSION:
        raise ValueError("unsupported external factor review manifest schema")
    if manifest.get("source_id") != source.source_id:
        raise ValueError("review manifest source_id mismatch")
    if manifest.get("source_commit") != source.commit:
        raise ValueError("review manifest source_commit mismatch")
    reviewer = str(manifest.get("reviewed_by", "")).strip()
    rationale = str(manifest.get("rationale", "")).strip()
    reviewed_at = str(manifest.get("reviewed_at", "")).strip()
    if not reviewer or not rationale or not reviewed_at:
        raise ValueError("review manifest actor, rationale and timestamp are required")
    try:
        parsed_reviewed_at = datetime.fromisoformat(
            reviewed_at.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError("reviewed_at must be ISO-8601") from exc
    if parsed_reviewed_at.tzinfo is None:
        raise ValueError("reviewed_at must include timezone")
    raw_factors = manifest.get("factors")
    if not isinstance(raw_factors, list) or not raw_factors:
        raise ValueError("review manifest factors must be non-empty")
    required = {
        "upstream_id",
        "upstream_path",
        "upstream_blob_sha",
        "nickname",
        "themes",
        "formula_latex",
        "columns_required",
        "frequency",
        "min_warmup_bars",
        "requires_sector",
        "notes",
    }
    rows: list[dict[str, Any]] = []
    for raw in raw_factors:
        if not isinstance(raw, Mapping):
            raise ValueError("review manifest factor must be a mapping")
        missing = sorted(required - set(raw))
        extra = sorted(set(raw) - required)
        if missing or extra:
            raise ValueError(
                "review manifest factor fields invalid: "
                f"missing={missing}, extra={extra}"
            )
        upstream_id = str(raw["upstream_id"]).strip()
        formula = str(raw["formula_latex"]).strip()
        relative = str(raw["upstream_path"]).replace("\\", "/").strip()
        path = PurePosixPath(relative)
        if (
            not upstream_id
            or not formula
            or not relative
            or path.is_absolute()
            or ".." in path.parts
        ):
            raise ValueError("review manifest id/formula/path is invalid")
        expected_blob = str(raw["upstream_blob_sha"]).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{40}", expected_blob):
            raise ValueError("review manifest upstream_blob_sha must be Git SHA")
        actual_blob = _git(
            root, "rev-parse", f"{source.commit}:{relative}"
        ).lower()
        if actual_blob != expected_blob:
            raise ValueError(
                f"review manifest file blob mismatch: {relative}"
            )
        themes = _string_list(
            raw["themes"], field="themes", path=root / relative
        )
        columns = _string_list(
            raw["columns_required"],
            field="columns_required",
            path=root / relative,
        )
        frequency = _string_list(
            raw["frequency"], field="frequency", path=root / relative
        )
        warmup = int(raw["min_warmup_bars"])
        if warmup < 0:
            raise ValueError("review manifest min_warmup_bars cannot be negative")
        rows.append(
            {
                "source_id": source.source_id,
                "source_commit": source.commit,
                "upstream_id": upstream_id,
                "zoo": "review_manifest",
                "upstream_path": relative,
                "upstream_blob_sha": actual_blob,
                "nickname": str(raw["nickname"]),
                "themes": themes,
                "formula_latex": formula,
                "columns_required": columns,
                "frequency": frequency,
                "min_warmup_bars": warmup,
                "requires_sector": bool(raw["requires_sector"]),
                "notes": str(raw["notes"]),
            }
        )
    ids = [row["upstream_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("review manifest contains duplicate upstream_id")
    payload: dict[str, Any] = {
        "schema_version": DISCOVERY_SCHEMA_VERSION,
        "source": source.metadata(),
        "discovery_mode": "review_manifest",
        "review": {
            "reviewed_by": reviewer,
            "reviewed_at": reviewed_at,
            "rationale": rationale,
        },
        "factor_count": len(rows),
        "factors": rows,
        "upstream_code_executed": False,
    }
    payload["inventory_hash"] = _json_hash(payload)
    return payload


def _candidate_id(source_id: str, upstream_id: str) -> str:
    normalized = _SAFE_ID.sub(
        "_",
        str(upstream_id).strip().lower(),
    ).strip("_")
    if not normalized or not normalized[0].isalpha():
        normalized = f"alpha_{normalized}"
    source_prefix = "vibe" if source_id == "vibe_trading" else source_id
    return f"external_{source_prefix}_{normalized}"


def build_import_draft(
    inventory: dict[str, Any],
    *,
    upstream_ids: Iterable[str],
) -> dict[str, Any]:
    """为人工复核生成不可执行的 imported 草案，不修改正式目录。"""
    selected_ids = list(dict.fromkeys(map(str, upstream_ids)))
    by_id = {
        str(row["upstream_id"]): row
        for row in inventory.get("factors", [])
    }
    unknown = sorted(set(selected_ids) - set(by_id))
    if unknown:
        raise KeyError("发现清单中不存在: " + ", ".join(unknown))
    source = dict(inventory["source"])
    factors = []
    for upstream_id in selected_ids:
        row = by_id[upstream_id]
        factor_id = _candidate_id(source["source_id"], upstream_id)
        source_prefix = (
            "vibe" if source["source_id"] == "vibe_trading"
            else source["source_id"]
        )
        output_prefix = f"external_{source_prefix}_"
        factors.append(
            {
                "factor_id": factor_id,
                "version": "0.1.0",
                "output_column": (
                    factor_id.replace(output_prefix, "candidate_", 1)
                    if source["source_id"] == "vibe_trading"
                    else factor_id.replace("external_", "candidate_", 1)
                ),
                "display_name": row["nickname"] or upstream_id,
                "description": "待人工补充经济含义与本地实现说明。",
                "family": (
                    str(row["themes"][0])
                    if row.get("themes")
                    else "unclassified"
                ),
                "direction": "unreviewed",
                "source_id": source["source_id"],
                "upstream_id": upstream_id,
                "upstream_path": row["upstream_path"],
                "upstream_blob_sha": row["upstream_blob_sha"],
                "formula_reference": row["formula_latex"],
                "secondary_attributions": [],
                "required_columns": row["columns_required"],
                "data_dependencies": [
                    f"daily_{column}"
                    for column in row["columns_required"]
                ],
                "parameters": {},
                "adapter": None,
                "proposed_adapter": None,
                "proposed_version": None,
                "requires_pit": bool(row.get("requires_sector", False)),
                "cross_sectional_context": "none",
                "review_blockers": [
                    "license_review_pending",
                    "economic_rationale_missing",
                    "pit_contract_unreviewed",
                    "local_adapter_missing",
                    "formula_equivalence_tests_missing",
                ],
                "lifecycle_status": "imported",
                "hypothesis_mode": "retrospective",
                "allowed_in_strategy": False,
            }
        )
    return {
        "schema_version": CANDIDATE_CATALOG_SCHEMA_VERSION,
        "draft": True,
        "discovery_inventory_hash": inventory.get("inventory_hash"),
        "review_required": [
            "license_and_attribution",
            "economic_rationale",
            "direction",
            "parameters",
            "pit_contract",
            "local_adapter",
            "formula_equivalence_tests",
        ],
        "sources": {source["source_id"]: {
            key: value
            for key, value in source.items()
            if key != "source_id"
        }},
        "factors": factors,
        "auto_merge": False,
        "auto_promote": False,
    }


@dataclass(frozen=True)
class CandidateImportBundle:
    """显式导入将写入的候选目录和只读计划。"""

    catalog_payload: dict[str, Any]
    report: dict[str, Any]


def _verified_inventory(inventory: dict[str, Any]) -> str:
    payload = deepcopy(inventory)
    inventory_hash = payload.pop("inventory_hash", None)
    if not inventory_hash or inventory_hash != _json_hash(payload):
        raise ValueError("discovery inventory_hash mismatch")
    if payload.get("upstream_code_executed") is not False:
        raise ValueError("discovery inventory code-execution boundary is invalid")
    return str(inventory_hash)


def build_import_bundle(
    *,
    catalog_payload: dict[str, Any],
    inventory: dict[str, Any],
    draft: dict[str, Any],
) -> CandidateImportBundle:
    """把未改动发现草案合并为 imported 候选；不写文件、不绑定适配器。"""
    inventory_hash = _verified_inventory(inventory)
    if draft.get("schema_version") != CANDIDATE_CATALOG_SCHEMA_VERSION:
        raise ValueError("unsupported candidate import draft schema")
    if draft.get("draft") is not True:
        raise ValueError("candidate import payload is not a draft")
    if draft.get("discovery_inventory_hash") != inventory_hash:
        raise ValueError("draft is not bound to this discovery inventory")
    if draft.get("auto_merge") is not False:
        raise ValueError("candidate import draft auto_merge boundary is invalid")
    if draft.get("auto_promote") is not False:
        raise ValueError("candidate import draft auto_promote boundary is invalid")
    raw_factors = draft.get("factors")
    if not isinstance(raw_factors, list) or not raw_factors:
        raise ValueError("candidate import draft factors must be non-empty")
    selected_ids = [str(row.get("upstream_id", "")) for row in raw_factors]
    expected = build_import_draft(inventory, upstream_ids=selected_ids)
    if _json_hash(draft) != _json_hash(expected):
        raise ValueError("candidate import draft changed after discovery")

    catalog = deepcopy(catalog_payload)
    if catalog.get("schema_version") != CANDIDATE_CATALOG_SCHEMA_VERSION:
        raise ValueError("unsupported external factor catalog schema")
    sources = catalog.get("sources")
    factors = catalog.get("factors")
    if not isinstance(sources, dict) or not isinstance(factors, list):
        raise ValueError("external factor catalog sources/factors are invalid")
    draft_sources = draft.get("sources")
    if not isinstance(draft_sources, dict) or len(draft_sources) != 1:
        raise ValueError("candidate import draft must bind exactly one source")
    source_id, source_payload = next(iter(draft_sources.items()))
    if sources.get(source_id) != source_payload:
        raise ValueError("candidate source changed or is not registered")

    current = [CandidateFactor.from_mapping(row) for row in factors]
    incoming = [CandidateFactor.from_mapping(row) for row in raw_factors]
    current_refs = {factor.factor_ref for factor in current}
    current_ids = {factor.factor_id for factor in current}
    current_outputs = {factor.output_column for factor in current}
    current_upstream = {
        (factor.source_id, factor.upstream_id) for factor in current
    }
    incoming_refs = [factor.factor_ref for factor in incoming]
    incoming_ids = [factor.factor_id for factor in incoming]
    incoming_outputs = [factor.output_column for factor in incoming]
    incoming_upstream = [
        (factor.source_id, factor.upstream_id) for factor in incoming
    ]
    if len(incoming_refs) != len(set(incoming_refs)):
        raise ValueError("candidate import draft has duplicate factor_ref")
    if len(incoming_ids) != len(set(incoming_ids)):
        raise ValueError("candidate import draft has duplicate factor_id")
    if len(incoming_outputs) != len(set(incoming_outputs)):
        raise ValueError("candidate import draft has duplicate output_column")
    if len(incoming_upstream) != len(set(incoming_upstream)):
        raise ValueError("candidate import draft has duplicate upstream identity")
    conflicts = []
    for factor in incoming:
        if factor.factor_ref in current_refs:
            conflicts.append(f"factor_ref:{factor.factor_ref}")
        if factor.factor_id in current_ids:
            conflicts.append(f"factor_id:{factor.factor_id}")
        if factor.output_column in current_outputs:
            conflicts.append(f"output_column:{factor.output_column}")
        if (factor.source_id, factor.upstream_id) in current_upstream:
            conflicts.append(f"upstream:{factor.source_id}/{factor.upstream_id}")
        if factor.lifecycle_status != "imported" or factor.adapter is not None:
            raise ValueError("new candidate must remain unbound imported")
        if factor.allowed_in_strategy:
            raise ValueError("new candidate cannot be strategy-authorized")
    if conflicts:
        raise ValueError("candidate import conflicts: " + ", ".join(conflicts))

    before_hash = _json_hash(catalog)
    factors.extend(deepcopy(raw_factors))
    report: dict[str, Any] = {
        "schema_version": 1,
        "operation": "discovery_draft_to_imported",
        "source_id": source_id,
        "discovery_inventory_hash": inventory_hash,
        "catalog_before_sha256": before_hash,
        "catalog_after_sha256": _json_hash(catalog),
        "imported_factor_refs": sorted(incoming_refs),
        "imported_count": len(incoming),
        "target_lifecycle_status": "imported",
        "adapter_bound_count": 0,
        "upstream_code_executed": False,
        "requires_explicit_apply": True,
        "auto_merge": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    report["evidence_hash"] = _json_hash(report)
    return CandidateImportBundle(catalog_payload=catalog, report=report)


def write_discovery(
    output_dir: str | Path,
    *,
    inventory: dict[str, Any],
    draft: dict[str, Any] | None = None,
) -> tuple[Path, ...]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "external_discovery_inventory.json"
    csv_path = target / "external_discovery_inventory.csv"
    atomic_write_json(json_path, inventory)
    rows = inventory.get("factors", [])
    atomic_write_csv(csv_path, pd.DataFrame(rows))
    paths: list[Path] = [json_path, csv_path]
    if draft is not None:
        draft_path = target / "external_factor_import_draft.yaml"
        fd, raw = tempfile.mkstemp(
            prefix=f".{draft_path.name}.",
            suffix=".tmp",
            dir=target,
        )
        temporary = Path(raw)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                yaml.safe_dump(
                    draft,
                    stream,
                    allow_unicode=True,
                    sort_keys=False,
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, draft_path)
        finally:
            temporary.unlink(missing_ok=True)
        paths.append(draft_path)
    return tuple(paths)
