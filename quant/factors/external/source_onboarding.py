"""新外部代码来源准入：固定 Git、许可证、NOTICE 与人工审查。"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
from typing import Any, Mapping

from .catalog import CANDIDATE_CATALOG_SCHEMA_VERSION, CandidateSource

SOURCE_ONBOARDING_SCHEMA_VERSION = 1
SOURCE_REVIEW_SCHEMA_VERSION = 1


def _sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class SourceOnboardingBundle:
    catalog_payload: dict[str, Any]
    report: dict[str, Any]
    source: CandidateSource


@dataclass(frozen=True)
class SourceReviewPacket:
    proposal: dict[str, Any]
    report: dict[str, Any]
    source: CandidateSource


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


def inspect_source_checkout(
    checkout: str | Path,
    *,
    license_path: str,
) -> dict[str, Any]:
    """只读提取干净 checkout 的固定 Git 与许可证身份。"""
    root = Path(checkout).resolve()
    if not (root / ".git").exists():
        raise ValueError(f"不是 Git checkout: {root}")
    path = PurePosixPath(str(license_path).replace("\\", "/").strip())
    if (
        not path.parts
        or path.is_absolute()
        or ".." in path.parts
    ):
        raise ValueError("license_path 必须是安全相对路径")
    commit = _git(root, "rev-parse", "HEAD").lower()
    repository = _normalise_repository(
        _git(root, "remote", "get-url", "origin")
    )
    dirty = _git(root, "status", "--porcelain", "--untracked-files=all")
    if dirty:
        raise ValueError("来源 checkout 必须干净，不能为未提交内容生成审查包")
    license_blob_sha = _git(
        root,
        "rev-parse",
        f"{commit}:{path.as_posix()}",
    ).lower()
    return {
        "checkout": str(root),
        "repository": repository,
        "commit": commit,
        "origin": repository,
        "clean": True,
        "license_path": path.as_posix(),
        "license_blob_sha": license_blob_sha,
        "verified": True,
    }


def build_source_review_packet(
    *,
    catalog_payload: Mapping[str, Any],
    source_id: str,
    license_name: str,
    notice_path: str,
    notice_sha256: str,
    observed_at: str,
    checkout_report: Mapping[str, Any],
    strategy_sha256: str | None = None,
) -> SourceReviewPacket:
    """生成默认未批准的来源提案；绝不授权登记或导入因子。"""
    if checkout_report.get("verified") is not True:
        raise ValueError("source checkout review is not verified")
    if checkout_report.get("clean") is not True:
        raise ValueError("source checkout review is not clean")
    try:
        date.fromisoformat(str(observed_at))
    except ValueError as exc:
        raise ValueError("observed_at 必须是 YYYY-MM-DD") from exc
    source = CandidateSource.from_mapping(
        source_id,
        {
            "repository": checkout_report.get("repository"),
            "commit": checkout_report.get("commit"),
            "license": license_name,
            "license_path": checkout_report.get("license_path"),
            "license_blob_sha": checkout_report.get("license_blob_sha"),
            "notice_path": notice_path,
            "notice_sha256": str(notice_sha256).lower(),
            "observed_at": observed_at,
        },
    )
    notice = PurePosixPath(source.notice_path)
    if (
        not notice.parts
        or notice.parts[0] != "notices"
        or notice.suffix.lower() != ".md"
    ):
        raise ValueError("new source notice_path must be notices/*.md")

    catalog = deepcopy(dict(catalog_payload))
    if catalog.get("schema_version") != CANDIDATE_CATALOG_SCHEMA_VERSION:
        raise ValueError("unsupported external factor catalog schema")
    sources = catalog.get("sources")
    factors = catalog.get("factors")
    if not isinstance(sources, dict) or not isinstance(factors, list):
        raise ValueError("external factor catalog sources/factors are invalid")
    existing = [
        CandidateSource.from_mapping(key, value)
        for key, value in sources.items()
    ]
    if source.source_id in sources:
        raise ValueError(f"source_id already registered: {source.source_id}")
    if any(item.repository == source.repository for item in existing):
        raise ValueError(f"repository already registered: {source.repository}")
    if any(item.notice_path == source.notice_path for item in existing):
        raise ValueError(f"notice_path already registered: {source.notice_path}")

    proposal: dict[str, Any] = {
        "schema_version": SOURCE_ONBOARDING_SCHEMA_VERSION,
        "source_id": source.source_id,
        "source": {
            key: value
            for key, value in source.metadata().items()
            if key != "source_id"
        },
        "license_review": {
            "decision": "pending",
            "reviewed_by": None,
            "reviewed_at": None,
            "rationale": None,
        },
        "auto_import_factors": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    evidence: dict[str, Any] = {
        "schema_version": SOURCE_REVIEW_SCHEMA_VERSION,
        "operation": "prepare_external_source_review",
        "source_id": source.source_id,
        "repository": source.repository,
        "commit": source.commit,
        "license": source.license,
        "license_path": source.license_path,
        "license_blob_sha": source.license_blob_sha,
        "notice_path": source.notice_path,
        "notice_sha256": source.notice_sha256,
        "proposal_sha256": _sha256(proposal),
        "catalog_sha256": _sha256(catalog),
        "formal_strategy_sha256": strategy_sha256,
        "factor_count": len(factors),
        "license_review_decision": "pending",
        "human_review_required": True,
        "onboarding_authorized": False,
        "requires_separate_candidate_source_apply": True,
        "auto_import_factors": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    return SourceReviewPacket(
        proposal=proposal,
        report=evidence,
        source=source,
    )


def build_source_onboarding_bundle(
    *,
    catalog_payload: Mapping[str, Any],
    proposal: Mapping[str, Any],
    checkout_report: Mapping[str, Any],
    notice_sha256: str,
) -> SourceOnboardingBundle:
    """构造只新增 source 的事务；不导入因子，也不修改策略。"""
    if proposal.get("schema_version") != SOURCE_ONBOARDING_SCHEMA_VERSION:
        raise ValueError("unsupported source onboarding schema")
    if proposal.get("auto_import_factors") is not False:
        raise ValueError("source proposal auto-import boundary is invalid")
    if proposal.get("auto_promote") is not False:
        raise ValueError("source proposal auto-promote boundary is invalid")
    if proposal.get("auto_modify_strategy") is not False:
        raise ValueError("source proposal strategy boundary is invalid")
    source_id = str(proposal.get("source_id", ""))
    raw_source = proposal.get("source")
    if not isinstance(raw_source, Mapping):
        raise ValueError("source proposal source must be a mapping")
    source = CandidateSource.from_mapping(source_id, raw_source)
    notice_path = PurePosixPath(source.notice_path)
    if not notice_path.parts or notice_path.parts[0] != "notices":
        raise ValueError("new source notice_path must be under notices/")
    if notice_path.suffix.lower() != ".md":
        raise ValueError("new source NOTICE must be a Markdown file")
    if str(notice_sha256).lower() != source.notice_sha256:
        raise ValueError("NOTICE file does not match notice_sha256")

    review = proposal.get("license_review")
    if not isinstance(review, Mapping):
        raise ValueError("license_review must be a mapping")
    if review.get("decision") != "approve":
        raise ValueError("source license review is not approved")
    reviewer_value = review.get("reviewed_by")
    rationale_value = review.get("rationale")
    reviewed_at_value = review.get("reviewed_at")
    reviewer = (
        reviewer_value.strip()
        if isinstance(reviewer_value, str)
        else ""
    )
    rationale = (
        rationale_value.strip()
        if isinstance(rationale_value, str)
        else ""
    )
    reviewed_at = (
        reviewed_at_value.strip()
        if isinstance(reviewed_at_value, str)
        else ""
    )
    if not reviewer or not rationale or not reviewed_at:
        raise ValueError("license review actor, rationale and timestamp are required")
    try:
        parsed_reviewed_at = datetime.fromisoformat(
            reviewed_at.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError("license review timestamp must be ISO-8601") from exc
    if parsed_reviewed_at.tzinfo is None:
        raise ValueError("license review timestamp must include timezone")

    expected_checkout = {
        "repository": source.repository,
        "commit": source.commit,
        "origin": source.repository,
        "clean": True,
        "license_path": source.license_path,
        "license_blob_sha": source.license_blob_sha,
        "verified": True,
    }
    for field, expected in expected_checkout.items():
        actual = checkout_report.get(field)
        if field == "origin":
            actual = str(actual).removesuffix(".git")
        if actual != expected:
            raise ValueError(f"source checkout mismatch: {field}")

    catalog = deepcopy(dict(catalog_payload))
    if catalog.get("schema_version") != CANDIDATE_CATALOG_SCHEMA_VERSION:
        raise ValueError("unsupported external factor catalog schema")
    sources = catalog.get("sources")
    factors = catalog.get("factors")
    if not isinstance(sources, dict) or not isinstance(factors, list):
        raise ValueError("external factor catalog sources/factors are invalid")
    existing = [
        CandidateSource.from_mapping(key, value)
        for key, value in sources.items()
    ]
    if source.source_id in sources:
        raise ValueError(f"source_id already registered: {source.source_id}")
    if any(item.repository == source.repository for item in existing):
        raise ValueError(f"repository already registered: {source.repository}")
    if any(item.notice_path == source.notice_path for item in existing):
        raise ValueError(f"notice_path already registered: {source.notice_path}")

    before_hash = _sha256(catalog)
    sources[source.source_id] = deepcopy(dict(raw_source))
    report: dict[str, Any] = {
        "schema_version": SOURCE_ONBOARDING_SCHEMA_VERSION,
        "operation": "register_external_source",
        "source_id": source.source_id,
        "repository": source.repository,
        "commit": source.commit,
        "license": source.license,
        "license_path": source.license_path,
        "license_blob_sha": source.license_blob_sha,
        "notice_path": source.notice_path,
        "notice_sha256": source.notice_sha256,
        "reviewed_by": reviewer,
        "reviewed_at": reviewed_at,
        "review_rationale": rationale,
        "catalog_before_sha256": before_hash,
        "catalog_after_sha256": _sha256(catalog),
        "factor_count_before": len(factors),
        "factor_count_after": len(factors),
        "requires_explicit_apply": True,
        "auto_import_factors": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    report["evidence_hash"] = _sha256(report)
    return SourceOnboardingBundle(
        catalog_payload=catalog,
        report=report,
        source=source,
    )


__all__ = [
    "SOURCE_ONBOARDING_SCHEMA_VERSION",
    "SOURCE_REVIEW_SCHEMA_VERSION",
    "SourceOnboardingBundle",
    "SourceReviewPacket",
    "build_source_review_packet",
    "build_source_onboarding_bundle",
    "inspect_source_checkout",
]
