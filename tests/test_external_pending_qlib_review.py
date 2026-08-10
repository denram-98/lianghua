"""Qlib 预审证据必须保持可核验，并且不能越过人工批准边界。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from quant.factors.external import load_external_factor_catalog


REPO_ROOT = Path(__file__).resolve().parents[1]
REVIEW_ROOT = (
    REPO_ROOT / "research" / "reports" / "candidates" / "sources" / "review"
)
DRAFT_ROOT = (
    REPO_ROOT / "research" / "reports" / "candidates" / "sources" / "drafts"
)
EXPECTED_COMMIT = "d5379c520f66a39953bad76234a7019a72796fd0"
EXPECTED_LICENSE_BLOB = "9e841e7a26e4eb057b24511e7b92d42b257a80e5"
EXPECTED_FORMULA_BLOB = "4d11f3a34cc1d12728723956c8e9324556eee8e3"


def _canonical_sha256(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def test_qlib_v2_review_packet_is_pending_and_hash_bound() -> None:
    proposal_path = REVIEW_ROOT / "microsoft_qlib_v2.proposal.yaml"
    report_path = REVIEW_ROOT / "microsoft_qlib_v2.review.json"
    notice_path = DRAFT_ROOT / "microsoft_qlib_notice_draft_v2.md"
    proposal = yaml.safe_load(proposal_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert proposal["source_id"] == "microsoft_qlib"
    assert proposal["source"]["commit"] == EXPECTED_COMMIT
    assert proposal["source"]["license_blob_sha"] == EXPECTED_LICENSE_BLOB
    assert proposal["license_review"] == {
        "decision": "pending",
        "reviewed_by": None,
        "reviewed_at": None,
        "rationale": None,
    }
    assert proposal["auto_import_factors"] is False
    assert proposal["auto_promote"] is False
    assert proposal["auto_modify_strategy"] is False
    assert proposal["source"]["notice_sha256"] == hashlib.sha256(
        notice_path.read_bytes()
    ).hexdigest()

    assert report["proposal_sha256"] == _canonical_sha256(proposal)
    assert report["license_review_decision"] == "pending"
    assert report["human_review_required"] is True
    assert report["onboarding_authorized"] is False
    assert report["requires_separate_candidate_source_apply"] is True
    evidence = dict(report)
    evidence_hash = evidence.pop("evidence_hash")
    assert evidence_hash == _canonical_sha256(evidence)


def test_historical_qlib_formula_worksheet_remains_hash_bound() -> None:
    worksheet = (
        REVIEW_ROOT / "microsoft_qlib_formula_candidates.md"
    ).read_text(encoding="utf-8")
    assert "pending_formula_review" in worksheet
    assert EXPECTED_COMMIT in worksheet
    assert EXPECTED_FORMULA_BLOB in worksheet
    for identifier in ("KMID2", "RSV20", "VSTD20", "WVMA20"):
        assert identifier in worksheet

def test_qlib_factor_review_packet_is_pending_and_binds_four_blobs() -> None:
    proposal = yaml.safe_load(
        (
            REVIEW_ROOT / "microsoft_qlib.factor_review.proposal.yaml"
        ).read_text(encoding="utf-8")
    )
    report = json.loads(
        (
            REVIEW_ROOT / "microsoft_qlib.factor_review.review.json"
        ).read_text(encoding="utf-8")
    )

    assert proposal["operation"] == "prepare_external_factor_review"
    assert proposal["source_id"] == "microsoft_qlib"
    assert proposal["source_commit"] == EXPECTED_COMMIT
    assert proposal["source_license_review_decision"] == "pending"
    assert proposal["review"] == {
        "decision": "pending",
        "reviewed_by": None,
        "reviewed_at": None,
        "rationale": None,
    }
    assert proposal["auto_discover"] is False
    assert proposal["auto_import"] is False
    assert proposal["auto_compute"] is False
    assert proposal["auto_promote"] is False
    assert proposal["auto_modify_strategy"] is False
    entries = proposal["candidate_entries"]
    assert [entry["upstream_id"] for entry in entries] == [
        "KMID2",
        "RSV20",
        "VSTD20",
        "WVMA20",
    ]
    assert {
        entry["upstream_blob_sha"] for entry in entries
    } == {EXPECTED_FORMULA_BLOB}

    assert report["proposal_sha256"] == _canonical_sha256(proposal)
    assert report["source_registry_state"] == "unregistered"
    assert report["source_license_review_decision"] == "pending"
    assert report["candidate_count"] == 4
    assert report["human_review_required"] is True
    assert report["discovery_authorized"] is False
    assert report["upstream_code_executed"] is False
    evidence = dict(report)
    evidence_hash = evidence.pop("evidence_hash")
    assert evidence_hash == _canonical_sha256(evidence)


def test_approved_qlib_scope_registers_only_kmid2_and_rsv20() -> None:
    catalog = load_external_factor_catalog(
        REPO_ROOT / "research" / "config" / "external_factors.yaml"
    )
    application = json.loads(
        (
            REPO_ROOT
            / "research"
            / "reports"
            / "candidates"
            / "import"
            / "microsoft_qlib_kmid2_rsv20.application.json"
        ).read_text(encoding="utf-8")
    )
    finalization = json.loads(
        (
            REVIEW_ROOT
            / "microsoft_qlib_kmid2_rsv20.factor_review.finalization.json"
        ).read_text(encoding="utf-8")
    )

    source = catalog.sources["microsoft_qlib"]
    assert source.commit == EXPECTED_COMMIT
    assert source.license_blob_sha == EXPECTED_LICENSE_BLOB
    assert finalization["review_decision"] == "approve"
    assert finalization["candidate_count"] == 2
    assert finalization["manifest_authorized"] is True
    assert application["imported_factor_refs"] == [
        "external_microsoft_qlib_kmid2@0.1.0",
        "external_microsoft_qlib_rsv20@0.1.0",
    ]
    assert application["strategy_sha256_before"] == (
        application["strategy_sha256_after"]
    )
    qlib_factors = [
        factor for factor in catalog.factors
        if factor.source_id == "microsoft_qlib"
    ]
    assert {factor.upstream_id for factor in qlib_factors} == {
        "KMID2",
        "RSV20",
    }
    assert all(
        factor.lifecycle_status == "admission_evaluated"
        and factor.adapter is not None
        and factor.allowed_in_strategy is False
        for factor in qlib_factors
    )
    assert all(
        factor.upstream_id not in {"VSTD20", "WVMA20"}
        for factor in catalog.factors
    )
