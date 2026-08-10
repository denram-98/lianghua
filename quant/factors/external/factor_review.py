"""为任意固定外部来源生成不可直接发现的因子级待审包。"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any, Mapping

from .catalog import CandidateSource
from .discovery import discover_review_manifest, verify_source_checkout


FACTOR_REVIEW_INPUT_SCHEMA_VERSION = 1
FACTOR_REVIEW_PACKET_SCHEMA_VERSION = 1
_GIT_SHA = re.compile(r"[0-9a-f]{40}")


def _sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _git(checkout: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(checkout), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout.strip()


def _string_list(value: Any, *, field: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{field} 必须是非空字符串列表")
    items = [str(item).strip() for item in value]
    if not items or any(not item for item in items):
        raise ValueError(f"{field} 必须是非空字符串列表")
    return items


@dataclass(frozen=True)
class FactorReviewPacket:
    """待人工签字的因子审查提案及其证据报告。"""

    proposal: dict[str, Any]
    report: dict[str, Any]


@dataclass(frozen=True)
class FactorReviewFinalization:
    """经明确人工批准后生成的发现清单及其证据报告。"""

    manifest: dict[str, Any]
    report: dict[str, Any]


def build_factor_review_packet(
    checkout: str | Path,
    *,
    source_proposal: Mapping[str, Any],
    specification: Mapping[str, Any],
    catalog_sha256: str,
    strategy_sha256: str,
    source_registry_state: str,
) -> FactorReviewPacket:
    """固定候选公式文件身份，但不授权发现、导入、计算或晋升。"""
    if source_proposal.get("schema_version") != 1:
        raise ValueError("unsupported source proposal schema")
    source_id = str(source_proposal.get("source_id", "")).strip()
    source_payload = source_proposal.get("source")
    if not source_id or not isinstance(source_payload, Mapping):
        raise ValueError("source proposal identity is invalid")
    source = CandidateSource.from_mapping(source_id, source_payload)
    license_review = source_proposal.get("license_review")
    if not isinstance(license_review, Mapping):
        raise ValueError("source proposal license review is missing")
    license_decision = str(license_review.get("decision", "")).strip()
    if license_decision not in {"pending", "approve"}:
        raise ValueError("rejected source cannot prepare factor review")
    for field in (
        "auto_import_factors",
        "auto_promote",
        "auto_modify_strategy",
    ):
        if source_proposal.get(field) is not False:
            raise ValueError(f"source proposal boundary must be false: {field}")

    root = Path(checkout).resolve()
    verify_source_checkout(root, source=source)
    if specification.get("schema_version") != (
        FACTOR_REVIEW_INPUT_SCHEMA_VERSION
    ):
        raise ValueError("unsupported factor review input schema")
    if specification.get("source_id") != source.source_id:
        raise ValueError("factor review input source_id mismatch")
    if specification.get("source_commit") != source.commit:
        raise ValueError("factor review input source_commit mismatch")
    raw_candidates = specification.get("candidates")
    if not isinstance(raw_candidates, list) or not raw_candidates:
        raise ValueError("factor review candidates must be non-empty")

    required = {
        "upstream_id",
        "upstream_path",
        "nickname",
        "themes",
        "formula_latex",
        "columns_required",
        "frequency",
        "min_warmup_bars",
        "requires_sector",
        "notes",
    }
    candidates: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in raw_candidates:
        if not isinstance(raw, Mapping):
            raise ValueError("factor review candidate must be a mapping")
        missing = sorted(required - set(raw))
        extra = sorted(set(raw) - required)
        if missing or extra:
            raise ValueError(
                "factor review candidate fields invalid: "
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
            raise ValueError("factor review id/formula/path is invalid")
        if upstream_id in seen_ids:
            raise ValueError("factor review contains duplicate upstream_id")
        seen_ids.add(upstream_id)
        actual_blob = _git(
            root,
            "rev-parse",
            f"{source.commit}:{path.as_posix()}",
        ).lower()
        if not _GIT_SHA.fullmatch(actual_blob):
            raise ValueError(f"cannot bind upstream file blob: {relative}")
        warmup = int(raw["min_warmup_bars"])
        if warmup < 0:
            raise ValueError("min_warmup_bars cannot be negative")
        requires_sector = raw["requires_sector"]
        if not isinstance(requires_sector, bool):
            raise ValueError("requires_sector must be boolean")
        candidates.append(
            {
                "upstream_id": upstream_id,
                "upstream_path": path.as_posix(),
                "upstream_blob_sha": actual_blob,
                "nickname": str(raw["nickname"]).strip(),
                "themes": _string_list(raw["themes"], field="themes"),
                "formula_latex": formula,
                "columns_required": _string_list(
                    raw["columns_required"],
                    field="columns_required",
                ),
                "frequency": _string_list(
                    raw["frequency"],
                    field="frequency",
                ),
                "min_warmup_bars": warmup,
                "requires_sector": requires_sector,
                "notes": str(raw["notes"]).strip(),
            }
        )

    if source_registry_state not in {"registered", "unregistered"}:
        raise ValueError("invalid source registry state")
    proposal: dict[str, Any] = {
        "schema_version": FACTOR_REVIEW_PACKET_SCHEMA_VERSION,
        "operation": "prepare_external_factor_review",
        "source_id": source.source_id,
        "source_commit": source.commit,
        "source_proposal_sha256": _sha256(dict(source_proposal)),
        "source_license_review_decision": license_decision,
        "review": {
            "decision": "pending",
            "reviewed_by": None,
            "reviewed_at": None,
            "rationale": None,
        },
        "candidate_entries": candidates,
        "auto_discover": False,
        "auto_import": False,
        "auto_compute": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    evidence: dict[str, Any] = {
        "schema_version": FACTOR_REVIEW_PACKET_SCHEMA_VERSION,
        "operation": "prepare_external_factor_review",
        "source_id": source.source_id,
        "source_commit": source.commit,
        "source_registry_state": source_registry_state,
        "source_license_review_decision": license_decision,
        "source_proposal_sha256": proposal["source_proposal_sha256"],
        "proposal_sha256": _sha256(proposal),
        "catalog_sha256": str(catalog_sha256),
        "formal_strategy_sha256": str(strategy_sha256),
        "candidate_count": len(candidates),
        "human_review_required": True,
        "discovery_authorized": False,
        "upstream_code_executed": False,
        "auto_import": False,
        "auto_compute": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    return FactorReviewPacket(proposal=proposal, report=evidence)


def finalize_factor_review_manifest(
    checkout: str | Path,
    *,
    source: CandidateSource,
    prepared_proposal: Mapping[str, Any],
    preparation_report: Mapping[str, Any],
    reviewed_proposal: Mapping[str, Any],
    catalog_sha256: str,
    strategy_sha256: str,
    source_registered: bool,
) -> FactorReviewFinalization:
    """把唯一允许变化的人工 review 字段转换为正式发现清单。"""
    prepared = deepcopy(dict(prepared_proposal))
    report_before = deepcopy(dict(preparation_report))
    reviewed = deepcopy(dict(reviewed_proposal))
    if not source_registered:
        raise ValueError("factor review source must be registered first")
    if prepared.get("operation") != "prepare_external_factor_review":
        raise ValueError("invalid prepared factor review operation")
    if report_before.get("operation") != "prepare_external_factor_review":
        raise ValueError("invalid factor review preparation report")
    if report_before.get("proposal_sha256") != _sha256(prepared):
        raise ValueError("prepared factor review proposal hash mismatch")
    expected_evidence = deepcopy(report_before)
    evidence_hash = expected_evidence.pop("evidence_hash", None)
    if not evidence_hash or evidence_hash != _sha256(expected_evidence):
        raise ValueError("factor review preparation evidence hash mismatch")
    if (
        prepared.get("source_id") != source.source_id
        or prepared.get("source_commit") != source.commit
    ):
        raise ValueError("prepared factor review source mismatch")

    review = reviewed.get("review")
    if not isinstance(review, Mapping):
        raise ValueError("reviewed factor proposal review is missing")
    expected_reviewed = deepcopy(prepared)
    expected_reviewed["review"] = dict(review)
    if reviewed != expected_reviewed:
        raise ValueError("reviewed factor proposal changed outside review fields")
    if review.get("decision") != "approve":
        raise ValueError("factor review is not approved")
    reviewer = str(review.get("reviewed_by", "")).strip()
    reviewed_at = str(review.get("reviewed_at", "")).strip()
    rationale = str(review.get("rationale", "")).strip()
    if not reviewer or not reviewed_at or not rationale:
        raise ValueError("factor review actor, rationale and timestamp are required")
    try:
        parsed = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("factor review reviewed_at must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError("factor review reviewed_at must include timezone")
    if any(
        reviewed.get(field) is not False
        for field in (
            "auto_discover",
            "auto_import",
            "auto_compute",
            "auto_promote",
            "auto_modify_strategy",
        )
    ):
        raise ValueError("factor review isolation boundary changed")

    entries = reviewed.get("candidate_entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("reviewed factor proposal candidates are missing")
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "source_id": source.source_id,
        "source_commit": source.commit,
        "reviewed_by": reviewer,
        "reviewed_at": reviewed_at,
        "rationale": rationale,
        "factors": deepcopy(entries),
    }
    inventory = discover_review_manifest(
        checkout,
        source=source,
        manifest=manifest,
    )
    evidence: dict[str, Any] = {
        "schema_version": FACTOR_REVIEW_PACKET_SCHEMA_VERSION,
        "operation": "finalize_external_factor_review",
        "source_id": source.source_id,
        "source_commit": source.commit,
        "source_registered": True,
        "prepared_proposal_sha256": _sha256(prepared),
        "preparation_evidence_hash": evidence_hash,
        "reviewed_proposal_sha256": _sha256(reviewed),
        "manifest_sha256": _sha256(manifest),
        "discovery_inventory_preview_hash": inventory["inventory_hash"],
        "catalog_sha256": str(catalog_sha256),
        "formal_strategy_sha256": str(strategy_sha256),
        "candidate_count": len(entries),
        "review_decision": "approve",
        "reviewed_by": reviewer,
        "reviewed_at": reviewed_at,
        "manifest_authorized": True,
        "discovery_executed": False,
        "upstream_code_executed": False,
        "auto_import": False,
        "auto_compute": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    return FactorReviewFinalization(manifest=manifest, report=evidence)


__all__ = [
    "FACTOR_REVIEW_INPUT_SCHEMA_VERSION",
    "FACTOR_REVIEW_PACKET_SCHEMA_VERSION",
    "FactorReviewPacket",
    "FactorReviewFinalization",
    "build_factor_review_packet",
    "finalize_factor_review_manifest",
]
