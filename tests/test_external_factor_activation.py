"""computable 人工决定必须绑定技术 readiness 证据。"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from quant.factors.external import (
    CandidateFactor,
    build_computable_activation_bundle,
    build_computable_activation_decision,
    evaluate_computable_activation_readiness,
    load_external_factor_catalog,
)
from quant.research import load_hypothesis_registry
from research.pipeline import apply_candidate_activation as activation_pipeline
from research.pipeline import prepare_candidate_activation as readiness_pipeline
from research.pipeline import (
    record_candidate_activation_decision as decision_pipeline,
)

READINESS_PATH = Path(
    "research/reports/candidates/activation/activation_readiness.json"
)


def _sha256(value: dict) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _readiness() -> dict:
    return json.loads(READINESS_PATH.read_text(encoding="utf-8"))


def _activation_inputs() -> tuple[dict, dict, dict, dict, dict]:
    catalog = yaml.safe_load(
        Path("research/config/external_factors.yaml").read_text(
            encoding="utf-8"
        )
    )
    active = yaml.safe_load(
        Path("research/config/external_hypotheses.yaml").read_text(
            encoding="utf-8"
        )
    )
    raw_factor = next(
        row
        for row in catalog["factors"]
        if row["factor_id"] == "external_vibe_corr_rewire_stability"
    )
    raw_factor.update(
        {
            "version": "0.1.0",
            "adapter": None,
            "proposed_adapter": "academic_corr_rewire",
            "proposed_version": "1.0.0",
            "review_blockers": [
                "local_adapter_binding_pending",
                "computable_upgrade_requires_human_approval",
            ],
            "lifecycle_status": "imported",
        }
    )
    factor = CandidateFactor.from_mapping(raw_factor)
    pending_rows = [
        row
        for row in active["hypotheses"]
        if row["hypothesis_id"]
        == "external_correlation_rewiring_stability"
    ]
    active["hypotheses"] = [
        row
        for row in active["hypotheses"]
        if row not in pending_rows
    ]
    pending = {"schema_version": 1, "hypotheses": pending_rows}
    registered = load_hypothesis_registry(
        "research/config/external_hypotheses.yaml"
    ).get("external_correlation_rewiring_stability@1.0.0")
    readiness = {
        "schema_version": 1,
        "current_factor_ref": factor.factor_ref,
        "proposed_factor_ref": (
            f"{factor.factor_id}@{factor.proposed_version}"
        ),
        "proposed_adapter": factor.proposed_adapter,
        "parameters_sha256": _sha256(dict(factor.parameters)),
        "candidate_definition_hash": factor.metadata()[
            "candidate_definition_hash"
        ],
        "pending_hypothesis_ref": registered.hypothesis_ref,
        "pending_hypothesis_definition_sha256": (
            registered.definition_sha256
        ),
        "technical_ready": True,
        "issues": [],
        "human_approval_required": True,
        "activation_authorized": False,
        "auto_activate": False,
        "auto_modify_strategy": False,
    }
    readiness["evidence_hash"] = _sha256(readiness)
    decision = build_computable_activation_decision(
        readiness_report=readiness,
        decision="approve",
        decided_by="workspace_user",
        rationale="fixture approval",
        decided_at="2026-08-01T00:00:00+00:00",
    )
    return catalog, active, pending, readiness, decision


def test_approved_decision_is_bound_to_ready_evidence() -> None:
    _, _, _, readiness, _ = _activation_inputs()
    decision = build_computable_activation_decision(
        readiness_report=readiness,
        decision="approve",
        decided_by="workspace_user",
        rationale="批准隔离升级并运行七候选 Bench。",
        decided_at="2026-08-01T00:00:00+00:00",
    )

    assert decision["readiness_evidence_hash"] == readiness["evidence_hash"]
    assert decision["catalog_activation_authorized"] is True
    assert decision["pending_hypothesis_ref"] == (
        readiness["pending_hypothesis_ref"]
    )
    assert decision["pending_hypothesis_definition_sha256"] == (
        readiness["pending_hypothesis_definition_sha256"]
    )
    assert decision["auto_activate"] is False
    assert decision["auto_modify_strategy"] is False


def test_approved_decision_rejects_tampered_evidence() -> None:
    _, _, _, readiness, _ = _activation_inputs()
    readiness["parameters_sha256"] = "f" * 64

    with pytest.raises(ValueError, match="evidence_hash mismatch"):
        build_computable_activation_decision(
            readiness_report=readiness,
            decision="approve",
            decided_by="workspace_user",
            rationale="test",
        )


def test_approved_decision_rejects_rehashed_unready_evidence() -> None:
    _, _, _, readiness, _ = _activation_inputs()
    readiness = deepcopy(readiness)
    readiness["technical_ready"] = False
    readiness["issues"] = ["test_issue"]
    readiness.pop("evidence_hash")
    readiness["evidence_hash"] = _sha256(readiness)

    with pytest.raises(ValueError, match="not technically ready"):
        build_computable_activation_decision(
            readiness_report=readiness,
            decision="approve",
            decided_by="workspace_user",
            rationale="test",
        )


def test_approved_decision_rejects_legacy_readiness_without_hypothesis() -> None:
    with pytest.raises(ValueError, match="pending hypothesis identity is missing"):
        build_computable_activation_decision(
            readiness_report=_readiness(),
            decision="approve",
            decided_by="workspace_user",
            rationale="legacy evidence must be regenerated",
        )


def test_activation_evidence_default_paths_are_factor_scoped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(readiness_pipeline, "RESEARCH_ROOT", tmp_path)
    monkeypatch.setattr(decision_pipeline, "RESEARCH_ROOT", tmp_path)
    factor_ref = "external_example@0.1.0"
    readiness = {"current_factor_ref": factor_ref}

    assert readiness_pipeline._default_output_path(factor_ref).name == (
        "external_example__0.1.0.readiness.json"
    )
    assert decision_pipeline._default_output_path(readiness).name == (
        "external_example__0.1.0.decision.json"
    )


def test_activation_decision_cli_refuses_to_overwrite_existing_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, _, readiness, _ = _activation_inputs()
    readiness_path = tmp_path / "readiness.json"
    output = tmp_path / "decision.json"
    readiness_path.write_text(
        json.dumps(readiness, ensure_ascii=False),
        encoding="utf-8",
    )
    output.write_bytes(b"original decision bytes")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "record_candidate_activation_decision.py",
            "--decision",
            "approve",
            "--decided-by",
            "workspace_user",
            "--rationale",
            "fixture approval",
            "--readiness",
            str(readiness_path),
            "--output",
            str(output),
        ],
    )

    with pytest.raises(ValueError, match="一次性证据目标已存在"):
        decision_pipeline.main()

    assert output.read_bytes() == b"original decision bytes"


def test_activation_readiness_requires_frozen_notice_provenance(
    tmp_path: Path,
) -> None:
    catalog_payload, _, pending_payload, readiness, _ = _activation_inputs()
    config = tmp_path / "config"
    config.mkdir()
    shutil.copytree("research/config/notices", config / "notices")
    catalog_path = config / "external_factors.yaml"
    pending_path = config / "pending.yaml"
    catalog_path.write_text(
        yaml.safe_dump(catalog_payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    pending_path.write_text(
        yaml.safe_dump(pending_payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    catalog = load_external_factor_catalog(catalog_path)
    factor_ref = readiness["current_factor_ref"]
    factor = catalog.selected([factor_ref])[0]
    source = catalog.sources[factor.source_id]
    attribution = factor.secondary_attributions[0]
    source_check = {
        "kind": "source",
        "name": source.source_id,
        "repository": source.repository,
        "commit": source.commit,
        "license_path": source.license_path,
        "license_blob_sha": source.license_blob_sha,
        "notice_path": source.notice_path,
        "notice_sha256": source.notice_sha256,
        "verified": True,
    }
    provenance = {
        "schema_version": 1,
        "catalog_hash": catalog.snapshot()["catalog_hash"],
        "all_verified": True,
        "checks": [
            source_check,
            {
                "kind": "attribution",
                "name": attribution.name,
                "repository": attribution.repository,
                "commit": attribution.commit,
                "license_path": attribution.license_path,
                "license_blob_sha": attribution.license_blob_sha,
                "evidence_path": attribution.path,
                "evidence_blob_sha": attribution.blob_sha,
                "verified": True,
            },
        ],
        "auto_modify_strategy": False,
    }
    provenance["evidence_hash"] = _sha256(provenance)
    performance = {
        "schema_version": 1,
        "current_factor_ref": factor.factor_ref,
        "subject": readiness["proposed_factor_ref"],
        "adapter": factor.proposed_adapter,
        "parameters": dict(factor.parameters),
        "parameters_sha256": readiness["parameters_sha256"],
        "max_seconds": 30.0,
        "passed": True,
        "price_rows": 1000,
        "price_dates": 100,
        "price_codes": 10,
        "membership_rows": 800,
        "valid_membership_rows": 700,
        "context_sha256": "c" * 64,
        "output_sha256": "d" * 64,
        "auto_modify_strategy": False,
    }
    performance["evidence_hash"] = _sha256(performance)
    performance["elapsed_seconds"] = 1.0
    performance["rows_per_second"] = 1000.0
    formula = {
        "schema_version": 1,
        "current_factor_ref": factor.factor_ref,
        "subject": readiness["proposed_factor_ref"],
        "adapter": factor.proposed_adapter,
        "parameters": dict(factor.parameters),
        "parameters_sha256": readiness["parameters_sha256"],
        "candidate_definition_hash": factor.metadata()[
            "candidate_definition_hash"
        ],
        "upstream_path": factor.upstream_path,
        "upstream_blob_sha": factor.upstream_blob_sha,
        "fixture_sha256": "1" * 64,
        "expected_output_sha256": "2" * 64,
        "actual_output_sha256": "3" * 64,
        "fixture_rows": 20,
        "keys_match": True,
        "deterministic": True,
        "nan_mismatch_count": 0,
        "infinite_mismatch_count": 0,
        "finite_comparison_count": 10,
        "max_abs_error": 0.0,
        "rtol": 1e-10,
        "atol": 1e-12,
        "passed": True,
        "issues": [],
        "upstream_code_executed": False,
        "auto_activate": False,
        "auto_modify_strategy": False,
    }
    formula["evidence_hash"] = _sha256(formula)
    formula["compute_seconds"] = 0.01
    pending = load_hypothesis_registry(pending_path)

    accepted = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=provenance,
        formula_report=formula,
        performance_report=performance,
        pending_hypotheses=pending,
    )
    without_notice = deepcopy(provenance)
    without_notice["checks"][0].pop("notice_sha256")
    rejected = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=without_notice,
        formula_report=formula,
        performance_report=performance,
        pending_hypotheses=pending,
    )

    assert accepted["technical_ready"] is True
    assert accepted["provenance_evidence_hash"] == (
        provenance["evidence_hash"]
    )
    assert accepted["performance_evidence_hash"] == (
        performance["evidence_hash"]
    )
    assert accepted["formula_evidence_hash"] == formula["evidence_hash"]
    registered = pending.get(
        "external_correlation_rewiring_stability@1.0.0"
    )
    assert accepted["pending_hypothesis_ref"] == registered.hypothesis_ref
    assert accepted["pending_hypothesis_definition_sha256"] == (
        registered.definition_sha256
    )
    assert rejected["technical_ready"] is False
    assert "primary_source_checkout_not_verified" in rejected["issues"]

    tampered_performance = deepcopy(performance)
    tampered_performance["passed"] = False
    bad_performance = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=provenance,
        formula_report=formula,
        performance_report=tampered_performance,
        pending_hypotheses=pending,
    )
    tampered_provenance = deepcopy(provenance)
    tampered_provenance["all_verified"] = False
    bad_provenance = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=tampered_provenance,
        formula_report=formula,
        performance_report=performance,
        pending_hypotheses=pending,
    )

    assert "performance_evidence_hash_mismatch" in bad_performance["issues"]
    assert "provenance_evidence_hash_mismatch" in bad_provenance["issues"]

    wrong_adapter = deepcopy(performance)
    runtime = {
        key: wrong_adapter.pop(key)
        for key in ("elapsed_seconds", "rows_per_second")
    }
    wrong_adapter.pop("evidence_hash")
    wrong_adapter["adapter"] = "different_adapter"
    wrong_adapter["evidence_hash"] = _sha256(wrong_adapter)
    wrong_adapter.update(runtime)
    bad_adapter = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=provenance,
        formula_report=formula,
        performance_report=wrong_adapter,
        pending_hypotheses=pending,
    )
    inconsistent_runtime = deepcopy(performance)
    inconsistent_runtime["elapsed_seconds"] = 31.0
    bad_runtime = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=provenance,
        formula_report=formula,
        performance_report=inconsistent_runtime,
        pending_hypotheses=pending,
    )

    assert "performance_adapter_mismatch" in bad_adapter["issues"]
    assert "performance_evidence_hash_mismatch" not in bad_adapter["issues"]
    assert "performance_pass_flag_inconsistent" in bad_runtime["issues"]

    tampered_formula = deepcopy(formula)
    tampered_formula["passed"] = False
    bad_formula = evaluate_computable_activation_readiness(
        catalog=catalog,
        factor_ref=factor_ref,
        provenance_report=provenance,
        formula_report=tampered_formula,
        performance_report=performance,
        pending_hypotheses=pending,
    )
    assert "formula_evidence_hash_mismatch" in bad_formula["issues"]


def test_activation_bundle_moves_only_approved_candidate_and_hypothesis() -> None:
    catalog, active, pending, readiness, decision = _activation_inputs()
    original_catalog = deepcopy(catalog)
    original_active = deepcopy(active)
    original_pending = deepcopy(pending)

    bundle = build_computable_activation_bundle(
        catalog_payload=catalog,
        active_hypotheses_payload=active,
        pending_hypotheses_payload=pending,
        readiness_report=readiness,
        decision_record=decision,
    )

    activated = next(
        row
        for row in bundle.catalog_payload["factors"]
        if row["factor_id"] == "external_vibe_corr_rewire_stability"
    )
    assert activated["version"] == "1.0.0"
    assert activated["adapter"] == "academic_corr_rewire"
    assert activated["proposed_adapter"] is None
    assert activated["review_blockers"] == []
    assert activated["lifecycle_status"] == "computable"
    assert len(bundle.active_hypotheses_payload["hypotheses"]) == (
        len(active["hypotheses"]) + 1
    )
    assert bundle.pending_hypotheses_payload is None
    assert bundle.report["requires_explicit_apply"] is True
    assert bundle.report["auto_activate"] is False
    assert bundle.report["auto_modify_strategy"] is False
    assert catalog == original_catalog
    assert active == original_active
    assert pending == original_pending


def test_activation_bundle_fails_if_catalog_changed_after_readiness() -> None:
    catalog, active, pending, readiness, decision = _activation_inputs()
    factor = next(
        row
        for row in catalog["factors"]
        if row["factor_id"] == "external_vibe_corr_rewire_stability"
    )
    factor["description"] += " changed"

    with pytest.raises(ValueError, match="definition changed"):
        build_computable_activation_bundle(
            catalog_payload=catalog,
            active_hypotheses_payload=active,
            pending_hypotheses_payload=pending,
            readiness_report=readiness,
            decision_record=decision,
        )


def test_activation_bundle_fails_if_pending_hypothesis_content_changed() -> None:
    catalog, active, pending, readiness, decision = _activation_inputs()
    pending["hypotheses"][0]["rationale"] += " changed"

    with pytest.raises(ValueError, match="definition changed after readiness"):
        build_computable_activation_bundle(
            catalog_payload=catalog,
            active_hypotheses_payload=active,
            pending_hypotheses_payload=pending,
            readiness_report=readiness,
            decision_record=decision,
        )


def test_activation_bundle_fails_if_pending_hypothesis_version_changed() -> None:
    catalog, active, pending, readiness, decision = _activation_inputs()
    pending["hypotheses"][0]["version"] = "1.0.1"

    with pytest.raises(ValueError, match="identity changed after readiness"):
        build_computable_activation_bundle(
            catalog_payload=catalog,
            active_hypotheses_payload=active,
            pending_hypotheses_payload=pending,
            readiness_report=readiness,
            decision_record=decision,
        )


def test_activation_bundle_rejects_rehashed_decision_hypothesis_tamper() -> None:
    catalog, active, pending, readiness, decision = _activation_inputs()
    decision = deepcopy(decision)
    decision["pending_hypothesis_ref"] = "replacement@1.0.0"
    decision.pop("evidence_hash")
    decision["evidence_hash"] = _sha256(decision)

    with pytest.raises(
        ValueError,
        match="decision/readiness mismatch: pending_hypothesis_ref",
    ):
        build_computable_activation_bundle(
            catalog_payload=catalog,
            active_hypotheses_payload=active,
            pending_hypotheses_payload=pending,
            readiness_report=readiness,
            decision_record=decision,
        )


def test_activation_bundle_rejects_unapproved_decision() -> None:
    catalog, active, pending, readiness, _ = _activation_inputs()
    rejected = build_computable_activation_decision(
        readiness_report=readiness,
        decision="reject",
        decided_by="workspace_user",
        rationale="fixture rejection",
        decided_at="2026-08-01T00:00:00+00:00",
    )

    with pytest.raises(ValueError, match="not approve"):
        build_computable_activation_bundle(
            catalog_payload=catalog,
            active_hypotheses_payload=active,
            pending_hypotheses_payload=pending,
            readiness_report=readiness,
            decision_record=rejected,
        )


def test_activation_file_transaction_rolls_back_partial_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "catalog.yaml"
    second = tmp_path / "hypotheses.yaml"
    first.write_text("old catalog", encoding="utf-8")
    second.write_text("old hypotheses", encoding="utf-8")
    staged = {
        first: activation_pipeline._stage_bytes(first, b"new catalog"),
        second: activation_pipeline._stage_bytes(second, b"new hypotheses"),
    }
    real_replace = activation_pipeline.os.replace
    calls = 0

    def fail_second_once(source: Path, target: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fixture commit failure")
        real_replace(source, target)

    monkeypatch.setattr(activation_pipeline.os, "replace", fail_second_once)

    with pytest.raises(OSError, match="fixture commit failure"):
        activation_pipeline._commit_staged(staged=staged)

    assert first.read_text(encoding="utf-8") == "old catalog"
    assert second.read_text(encoding="utf-8") == "old hypotheses"


def test_activation_file_transaction_can_remove_empty_pending(
    tmp_path: Path,
) -> None:
    catalog = tmp_path / "catalog.yaml"
    pending = tmp_path / "pending.yaml"
    catalog.write_text("old", encoding="utf-8")
    pending.write_text("pending", encoding="utf-8")
    staged = {
        catalog: activation_pipeline._stage_bytes(catalog, b"activated")
    }

    activation_pipeline._commit_staged(staged=staged, remove=(pending,))

    assert catalog.read_text(encoding="utf-8") == "activated"
    assert not pending.exists()


def test_activation_file_transaction_rolls_back_post_commit_validation(
    tmp_path: Path,
) -> None:
    target = tmp_path / "catalog.yaml"
    target.write_text("old", encoding="utf-8")
    staged = {
        target: activation_pipeline._stage_bytes(target, b"invalid new")
    }

    def reject_committed_files() -> None:
        raise ValueError("fixture post-commit validation failure")

    with pytest.raises(ValueError, match="post-commit validation failure"):
        activation_pipeline._commit_staged(
            staged=staged,
            post_commit=reject_committed_files,
        )

    assert target.read_text(encoding="utf-8") == "old"


def test_activation_cli_applies_verified_bundle_without_touching_strategy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog_payload, active_payload, pending_payload, readiness, decision = (
        _activation_inputs()
    )
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    shutil.copytree(
        "research/config/notices",
        config_dir / "notices",
    )
    catalog_path = config_dir / "external_factors.yaml"
    active_path = config_dir / "external_hypotheses.yaml"
    pending_path = config_dir / "pending.yaml"
    strategy_path = config_dir / "strategy.yaml"
    readiness_path = tmp_path / "readiness.json"
    decision_path = tmp_path / "decision.json"
    plan_path = tmp_path / "plan.json"
    application_path = tmp_path / "application.json"
    for path, payload in (
        (catalog_path, catalog_payload),
        (active_path, active_payload),
        (pending_path, pending_payload),
    ):
        path.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    readiness_path.write_text(
        json.dumps(readiness, ensure_ascii=False), encoding="utf-8"
    )
    decision_path.write_text(
        json.dumps(decision, ensure_ascii=False), encoding="utf-8"
    )
    strategy_before = b"formal strategy remains unchanged\n"
    strategy_path.write_bytes(strategy_before)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "apply_candidate_activation.py",
            "--catalog",
            str(catalog_path),
            "--active-hypotheses",
            str(active_path),
            "--pending-hypotheses",
            str(pending_path),
            "--readiness",
            str(readiness_path),
            "--decision",
            str(decision_path),
            "--strategy",
            str(strategy_path),
            "--plan-output",
            str(plan_path),
            "--application-output",
            str(application_path),
            "--apply",
        ],
    )

    activation_pipeline.main()

    activated_catalog = yaml.safe_load(
        catalog_path.read_text(encoding="utf-8")
    )
    activated = next(
        row
        for row in activated_catalog["factors"]
        if row["factor_id"] == "external_vibe_corr_rewire_stability"
    )
    assert activated["version"] == "1.0.0"
    assert activated["adapter"] == "academic_corr_rewire"
    assert not pending_path.exists()
    assert strategy_path.read_bytes() == strategy_before
    application = json.loads(application_path.read_text(encoding="utf-8"))
    assert application["applied"] is True
    assert application["strategy_sha256_before"] == (
        application["strategy_sha256_after"]
    )
