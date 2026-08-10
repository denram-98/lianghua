"""imported 外部候选升级为 computable 前的只读证据门禁。"""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from quant.research.hypothesis_registry import (
    FactorBinding,
    HypothesisDefinition,
    HypothesisRegistry,
    NegationCondition,
)

from .catalog import (
    CANDIDATE_CATALOG_SCHEMA_VERSION,
    CandidateFactor,
    ExternalFactorCatalog,
)
from .evidence import verify_evidence_report


def _sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _matches(row: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    return all(row.get(key) == value for key, value in expected.items())


def _hypothesis_from_mapping(
    value: Mapping[str, Any],
) -> HypothesisDefinition:
    raw = dict(value)
    binding_rows = raw.pop("factor_bindings", None)
    condition_rows = raw.pop("negation_conditions", None)
    if not isinstance(binding_rows, list) or not isinstance(
        condition_rows, list
    ):
        raise ValueError("hypothesis bindings/conditions must be lists")
    allowed = {
        "hypothesis_id",
        "version",
        "title",
        "statement",
        "rationale",
        "registration_mode",
        "registered_at",
        "universe",
        "horizon_days",
    }
    if set(raw) != allowed:
        raise ValueError("hypothesis definition fields changed")
    return HypothesisDefinition(
        **raw,
        factor_bindings=tuple(
            FactorBinding(**dict(row)) for row in binding_rows
        ),
        negation_conditions=tuple(
            NegationCondition(**dict(row)) for row in condition_rows
        ),
    )


def _verified_report(
    value: Mapping[str, Any],
    *,
    runtime_fields: tuple[str, ...],
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return verify_evidence_report(
            value,
            runtime_fields=runtime_fields,
        )
    except ValueError:
        return None, None


def evaluate_computable_activation_readiness(
    *,
    catalog: ExternalFactorCatalog,
    factor_ref: str,
    provenance_report: Mapping[str, Any],
    formula_report: Mapping[str, Any],
    performance_report: Mapping[str, Any],
    pending_hypotheses: HypothesisRegistry,
) -> dict[str, Any]:
    """核验技术证据；永不执行目录绑定或生命周期变更。"""
    factor: CandidateFactor = catalog.selected([factor_ref])[0]
    issues: list[str] = []
    if factor.lifecycle_status != "imported":
        issues.append("factor_not_imported")
    if factor.adapter is not None:
        issues.append("adapter_already_bound")
    if not factor.proposed_adapter or not factor.proposed_version:
        issues.append("proposed_binding_missing")
        proposed_ref = None
    else:
        proposed_ref = f"{factor.factor_id}@{factor.proposed_version}"
    allowed_blockers = {
        "local_adapter_binding_pending",
        "computable_upgrade_requires_human_approval",
    }
    unexpected_blockers = sorted(set(factor.review_blockers) - allowed_blockers)
    if unexpected_blockers:
        issues.extend(
            f"unresolved_blocker:{item}" for item in unexpected_blockers
        )
    if set(factor.review_blockers) != allowed_blockers:
        issues.append("approval_blockers_not_exact")

    parameters_sha256 = _sha256(dict(factor.parameters))
    pending_matches = []
    if proposed_ref is not None:
        for hypothesis_ref in pending_hypotheses.hypothesis_refs:
            definition = pending_hypotheses.get(hypothesis_ref)
            for binding in definition.factor_bindings:
                if (
                    binding.factor_ref == proposed_ref
                    and binding.parameters_sha256 == parameters_sha256
                ):
                    pending_matches.append(definition)
    if len(pending_matches) != 1:
        issues.append("pending_hypothesis_binding_not_unique")
        pending_hypothesis_ref = None
        pending_hypothesis_definition_sha256 = None
    else:
        matched_hypothesis = pending_matches[0]
        pending_hypothesis_ref = matched_hypothesis.hypothesis_ref
        pending_hypothesis_definition_sha256 = (
            matched_hypothesis.definition_sha256
        )

    provenance, provenance_evidence_hash = _verified_report(
        provenance_report,
        runtime_fields=("runtime_checkout_paths",),
    )
    if provenance is None:
        issues.append("provenance_evidence_hash_mismatch")
        provenance = {}
    if provenance.get("schema_version") != 1:
        issues.append("unsupported_provenance_schema")
    if provenance.get("all_verified") is not True:
        issues.append("provenance_not_verified")
    if provenance.get("auto_modify_strategy") is not False:
        issues.append("provenance_report_strategy_boundary_invalid")
    checks = provenance.get("checks", [])
    if not isinstance(checks, list):
        issues.append("provenance_checks_invalid")
        checks = []
    source = catalog.sources[factor.source_id]
    source_expected = {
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
    if not any(_matches(row, source_expected) for row in checks):
        issues.append("primary_source_checkout_not_verified")
    for attribution in factor.secondary_attributions:
        expected = {
            "kind": "attribution",
            "name": attribution.name,
            "repository": attribution.repository,
            "commit": attribution.commit,
            "license_path": attribution.license_path,
            "license_blob_sha": attribution.license_blob_sha,
            "evidence_path": attribution.path,
            "evidence_blob_sha": attribution.blob_sha,
            "verified": True,
        }
        if not any(_matches(row, expected) for row in checks):
            issues.append(
                f"secondary_attribution_not_verified:{attribution.name}"
            )

    formula, formula_evidence_hash = _verified_report(
        formula_report,
        runtime_fields=("compute_seconds",),
    )
    if formula is None:
        issues.append("formula_evidence_hash_mismatch")
        formula = {}
    if formula.get("schema_version") != 1:
        issues.append("unsupported_formula_schema")
    if formula.get("passed") is not True:
        issues.append("formula_verification_not_passed")
    if formula.get("current_factor_ref") != factor.factor_ref:
        issues.append("formula_current_factor_mismatch")
    if formula.get("subject") != proposed_ref:
        issues.append("formula_subject_mismatch")
    if formula.get("adapter") != factor.proposed_adapter:
        issues.append("formula_adapter_mismatch")
    if formula.get("parameters") != dict(factor.parameters):
        issues.append("formula_parameters_payload_mismatch")
    if formula.get("parameters_sha256") != parameters_sha256:
        issues.append("formula_parameters_mismatch")
    if (
        formula.get("candidate_definition_hash")
        != factor.metadata()["candidate_definition_hash"]
    ):
        issues.append("formula_candidate_definition_mismatch")
    if formula.get("upstream_path") != factor.upstream_path:
        issues.append("formula_upstream_path_mismatch")
    if formula.get("upstream_blob_sha") != factor.upstream_blob_sha:
        issues.append("formula_upstream_blob_mismatch")
    for field in (
        "fixture_sha256",
        "expected_output_sha256",
        "actual_output_sha256",
    ):
        value = formula.get(field)
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
        ):
            issues.append(f"formula_{field}_invalid")
    fixture_rows = formula.get("fixture_rows")
    if (
        isinstance(fixture_rows, bool)
        or not isinstance(fixture_rows, int)
        or fixture_rows <= 0
    ):
        issues.append("formula_fixture_rows_invalid")
    if formula.get("keys_match") is not True:
        issues.append("formula_keys_not_matched")
    if formula.get("deterministic") is not True:
        issues.append("formula_not_deterministic")
    if formula.get("nan_mismatch_count") != 0:
        issues.append("formula_nan_semantics_mismatch")
    if formula.get("infinite_mismatch_count") != 0:
        issues.append("formula_infinite_semantics_mismatch")
    if formula.get("issues") != []:
        issues.append("formula_report_has_issues")
    if formula.get("upstream_code_executed") is not False:
        issues.append("formula_upstream_execution_boundary_invalid")
    if formula.get("auto_activate") is not False:
        issues.append("formula_auto_activate_boundary_invalid")
    if formula.get("auto_modify_strategy") is not False:
        issues.append("formula_strategy_boundary_invalid")

    performance, performance_evidence_hash = _verified_report(
        performance_report,
        runtime_fields=("elapsed_seconds", "rows_per_second"),
    )
    if performance is None:
        issues.append("performance_evidence_hash_mismatch")
        performance = {}
    if performance.get("schema_version") != 1:
        issues.append("unsupported_performance_schema")
    if performance.get("passed") is not True:
        issues.append("performance_budget_not_passed")
    if performance.get("current_factor_ref") != factor.factor_ref:
        issues.append("performance_current_factor_mismatch")
    if performance.get("subject") != proposed_ref:
        issues.append("performance_subject_mismatch")
    if performance.get("adapter") != factor.proposed_adapter:
        issues.append("performance_adapter_mismatch")
    if performance.get("parameters") != dict(factor.parameters):
        issues.append("performance_parameters_payload_mismatch")
    if performance.get("parameters_sha256") != parameters_sha256:
        issues.append("performance_parameters_mismatch")
    if performance.get("auto_modify_strategy") is not False:
        issues.append("performance_report_strategy_boundary_invalid")
    for field in ("context_sha256", "output_sha256"):
        value = performance.get(field)
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
        ):
            issues.append(f"performance_{field}_invalid")
    numeric_counts = (
        "price_rows",
        "price_dates",
        "price_codes",
        "membership_rows",
        "valid_membership_rows",
    )
    counts: dict[str, int] = {}
    for field in numeric_counts:
        value = performance.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            issues.append(f"performance_{field}_invalid")
        else:
            counts[field] = value
    if (
        counts.get("membership_rows", 0)
        > counts.get("price_rows", 0)
    ):
        issues.append("performance_membership_rows_exceed_prices")
    if (
        counts.get("valid_membership_rows", 0)
        > counts.get("membership_rows", 0)
    ):
        issues.append("performance_valid_rows_exceed_membership")
    max_seconds = performance.get("max_seconds")
    elapsed_seconds = performance_report.get("elapsed_seconds")
    if (
        isinstance(max_seconds, bool)
        or not isinstance(max_seconds, (int, float))
        or not math.isfinite(float(max_seconds))
        or float(max_seconds) <= 0
    ):
        issues.append("performance_max_seconds_invalid")
    if (
        isinstance(elapsed_seconds, bool)
        or not isinstance(elapsed_seconds, (int, float))
        or not math.isfinite(float(elapsed_seconds))
        or float(elapsed_seconds) < 0
    ):
        issues.append("performance_elapsed_seconds_invalid")
    elif (
        isinstance(max_seconds, (int, float))
        and not isinstance(max_seconds, bool)
        and math.isfinite(float(max_seconds))
        and bool(performance.get("passed"))
        != (float(elapsed_seconds) <= float(max_seconds))
    ):
        issues.append("performance_pass_flag_inconsistent")

    technical_ready = not issues
    evidence: dict[str, Any] = {
        "schema_version": 1,
        "current_factor_ref": factor.factor_ref,
        "proposed_factor_ref": proposed_ref,
        "proposed_adapter": factor.proposed_adapter,
        "parameters_sha256": parameters_sha256,
        "candidate_definition_hash": factor.metadata()[
            "candidate_definition_hash"
        ],
        "pending_hypothesis_ref": pending_hypothesis_ref,
        "pending_hypothesis_definition_sha256": (
            pending_hypothesis_definition_sha256
        ),
        "provenance_evidence_hash": provenance_evidence_hash,
        "formula_evidence_hash": formula_evidence_hash,
        "performance_evidence_hash": performance_evidence_hash,
        "technical_ready": technical_ready,
        "issues": issues,
        "human_approval_required": True,
        "activation_authorized": False,
        "auto_activate": False,
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = _sha256(evidence)
    return evidence


def build_computable_activation_decision(
    *,
    readiness_report: Mapping[str, Any],
    decision: str,
    decided_by: str,
    rationale: str,
    decided_at: str | None = None,
) -> dict[str, Any]:
    """把人工决定绑定到不可变 readiness 证据；永不修改目录或策略。"""
    if decision not in {"approve", "reject"}:
        raise ValueError("decision must be approve or reject")
    if not decided_by.strip():
        raise ValueError("decided_by must not be empty")
    if not rationale.strip():
        raise ValueError("rationale must not be empty")

    readiness = dict(readiness_report)
    readiness_hash = readiness.pop("evidence_hash", None)
    if not readiness_hash or readiness_hash != _sha256(readiness):
        raise ValueError("readiness evidence_hash mismatch")
    if decision == "approve":
        if readiness.get("technical_ready") is not True:
            raise ValueError("cannot approve a factor that is not technically ready")
        if readiness.get("issues") != []:
            raise ValueError("cannot approve readiness evidence with issues")
        if readiness.get("human_approval_required") is not True:
            raise ValueError("readiness evidence does not require human approval")
        if readiness.get("activation_authorized") is not False:
            raise ValueError("readiness evidence has an invalid authorization state")
        hypothesis_ref = readiness.get("pending_hypothesis_ref")
        hypothesis_hash = readiness.get(
            "pending_hypothesis_definition_sha256"
        )
        if not isinstance(hypothesis_ref, str) or "@" not in hypothesis_ref:
            raise ValueError("readiness pending hypothesis identity is missing")
        if (
            not isinstance(hypothesis_hash, str)
            or len(hypothesis_hash) != 64
            or any(
                character not in "0123456789abcdef"
                for character in hypothesis_hash
            )
        ):
            raise ValueError("readiness pending hypothesis hash is missing")

    timestamp = decided_at or datetime.now(timezone.utc).isoformat()
    record: dict[str, Any] = {
        "schema_version": 1,
        "decision": decision,
        "decided_by": decided_by.strip(),
        "decided_at": timestamp,
        "rationale": rationale.strip(),
        "readiness_evidence_hash": readiness_hash,
        "current_factor_ref": readiness.get("current_factor_ref"),
        "proposed_factor_ref": readiness.get("proposed_factor_ref"),
        "proposed_adapter": readiness.get("proposed_adapter"),
        "parameters_sha256": readiness.get("parameters_sha256"),
        "pending_hypothesis_ref": readiness.get("pending_hypothesis_ref"),
        "pending_hypothesis_definition_sha256": readiness.get(
            "pending_hypothesis_definition_sha256"
        ),
        "catalog_activation_authorized": decision == "approve",
        "auto_activate": False,
        "auto_modify_strategy": False,
    }
    record["evidence_hash"] = _sha256(record)
    return record


@dataclass(frozen=True)
class ComputableActivationBundle:
    """显式激活将写入的三个配置载荷及其只读计划。"""

    catalog_payload: dict[str, Any]
    active_hypotheses_payload: dict[str, Any]
    pending_hypotheses_payload: dict[str, Any] | None
    report: dict[str, Any]


def _verified_evidence(
    value: Mapping[str, Any], *, name: str
) -> tuple[dict[str, Any], str]:
    payload = deepcopy(dict(value))
    evidence_hash = payload.pop("evidence_hash", None)
    if not evidence_hash or evidence_hash != _sha256(payload):
        raise ValueError(f"{name} evidence_hash mismatch")
    return payload, str(evidence_hash)


def _factor_bindings(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    bindings = definition.get("factor_bindings")
    if not isinstance(bindings, list):
        raise ValueError("pending hypothesis factor_bindings must be a list")
    if not all(isinstance(item, Mapping) for item in bindings):
        raise ValueError("pending hypothesis binding must be a mapping")
    return bindings


def build_computable_activation_bundle(
    *,
    catalog_payload: Mapping[str, Any],
    active_hypotheses_payload: Mapping[str, Any],
    pending_hypotheses_payload: Mapping[str, Any],
    readiness_report: Mapping[str, Any],
    decision_record: Mapping[str, Any],
) -> ComputableActivationBundle:
    """校验批准证据并构造 imported→computable 配置事务，不执行写入。"""
    readiness, readiness_hash = _verified_evidence(
        readiness_report, name="readiness"
    )
    decision, decision_hash = _verified_evidence(
        decision_record, name="decision"
    )
    if decision.get("decision") != "approve":
        raise ValueError("activation decision is not approve")
    if decision.get("catalog_activation_authorized") is not True:
        raise ValueError("catalog activation is not authorized")
    if decision.get("auto_activate") is not False:
        raise ValueError("activation decision auto_activate boundary is invalid")
    if decision.get("auto_modify_strategy") is not False:
        raise ValueError("activation decision strategy boundary is invalid")
    if decision.get("readiness_evidence_hash") != readiness_hash:
        raise ValueError("decision is not bound to this readiness evidence")
    if readiness.get("technical_ready") is not True or readiness.get("issues") != []:
        raise ValueError("readiness evidence is not technically ready")

    compared_fields = (
        "current_factor_ref",
        "proposed_factor_ref",
        "proposed_adapter",
        "parameters_sha256",
        "pending_hypothesis_ref",
        "pending_hypothesis_definition_sha256",
    )
    for field in compared_fields:
        if decision.get(field) != readiness.get(field):
            raise ValueError(f"decision/readiness mismatch: {field}")

    catalog = deepcopy(dict(catalog_payload))
    if catalog.get("schema_version") != CANDIDATE_CATALOG_SCHEMA_VERSION:
        raise ValueError("unsupported external factor catalog schema")
    factors = catalog.get("factors")
    if not isinstance(factors, list):
        raise ValueError("catalog factors must be a list")
    current_ref = str(readiness.get("current_factor_ref"))
    matches: list[tuple[int, CandidateFactor]] = []
    for index, raw in enumerate(factors):
        if not isinstance(raw, Mapping):
            raise ValueError("catalog factor must be a mapping")
        factor = CandidateFactor.from_mapping(raw)
        if factor.factor_ref == current_ref:
            matches.append((index, factor))
    if len(matches) != 1:
        raise ValueError("current factor definition is not unique")
    factor_index, factor = matches[0]
    if factor.lifecycle_status != "imported" or factor.adapter is not None:
        raise ValueError("current factor is not an unbound imported candidate")
    if factor.proposed_adapter != readiness.get("proposed_adapter"):
        raise ValueError("catalog proposed adapter does not match readiness")
    proposed_ref = f"{factor.factor_id}@{factor.proposed_version}"
    if proposed_ref != readiness.get("proposed_factor_ref"):
        raise ValueError("catalog proposed version does not match readiness")
    if _sha256(dict(factor.parameters)) != readiness.get("parameters_sha256"):
        raise ValueError("catalog parameters do not match readiness")
    if (
        factor.metadata()["candidate_definition_hash"]
        != readiness.get("candidate_definition_hash")
    ):
        raise ValueError("catalog candidate definition changed after readiness")

    active = deepcopy(dict(active_hypotheses_payload))
    pending = deepcopy(dict(pending_hypotheses_payload))
    if active.get("schema_version") != 1 or pending.get("schema_version") != 1:
        raise ValueError("unsupported hypothesis registry schema")
    active_rows = active.get("hypotheses")
    pending_rows = pending.get("hypotheses")
    if not isinstance(active_rows, list) or not isinstance(pending_rows, list):
        raise ValueError("hypotheses must be lists")

    matching_pending: list[tuple[int, Mapping[str, Any]]] = []
    parameters_sha256 = str(readiness.get("parameters_sha256"))
    for index, definition in enumerate(pending_rows):
        if not isinstance(definition, Mapping):
            raise ValueError("pending hypothesis must be a mapping")
        bindings = _factor_bindings(definition)
        if any(
            binding.get("factor_ref") == proposed_ref
            and binding.get("parameters_sha256") == parameters_sha256
            for binding in bindings
        ):
            matching_pending.append((index, definition))
    if len(matching_pending) != 1:
        raise ValueError("pending hypothesis binding is not unique")
    pending_index, hypothesis = matching_pending[0]
    hypothesis_definition = _hypothesis_from_mapping(hypothesis)
    hypothesis_ref = hypothesis_definition.hypothesis_ref
    if hypothesis_ref != readiness.get("pending_hypothesis_ref"):
        raise ValueError("pending hypothesis identity changed after readiness")
    if (
        hypothesis_definition.definition_sha256
        != readiness.get("pending_hypothesis_definition_sha256")
    ):
        raise ValueError("pending hypothesis definition changed after readiness")
    for definition in active_rows:
        if not isinstance(definition, Mapping):
            raise ValueError("active hypothesis must be a mapping")
        active_ref = (
            f"{definition.get('hypothesis_id')}@{definition.get('version')}"
        )
        if active_ref == hypothesis_ref:
            raise ValueError("hypothesis is already active")
        if any(
            binding.get("factor_ref") == proposed_ref
            for binding in _factor_bindings(definition)
        ):
            raise ValueError("proposed factor already has an active hypothesis")

    activated = deepcopy(dict(factors[factor_index]))
    activated["version"] = factor.proposed_version
    activated["adapter"] = factor.proposed_adapter
    activated["proposed_adapter"] = None
    activated["proposed_version"] = None
    activated["review_blockers"] = []
    activated["lifecycle_status"] = "computable"
    activated_factor = CandidateFactor.from_mapping(activated)
    if activated_factor.factor_ref != proposed_ref:
        raise ValueError("activated factor identity mismatch")
    factors[factor_index] = activated
    active_rows.append(deepcopy(dict(hypothesis)))
    del pending_rows[pending_index]
    pending_after = pending if pending_rows else None

    report: dict[str, Any] = {
        "schema_version": 1,
        "operation": "imported_to_computable",
        "current_factor_ref": current_ref,
        "activated_factor_ref": proposed_ref,
        "activated_adapter": activated_factor.adapter,
        "activated_hypothesis_ref": hypothesis_ref,
        "activated_hypothesis_definition_sha256": (
            hypothesis_definition.definition_sha256
        ),
        "parameters_sha256": parameters_sha256,
        "readiness_evidence_hash": readiness_hash,
        "decision_evidence_hash": decision_hash,
        "catalog_before_sha256": _sha256(dict(catalog_payload)),
        "catalog_after_sha256": _sha256(catalog),
        "active_hypotheses_before_sha256": _sha256(
            dict(active_hypotheses_payload)
        ),
        "active_hypotheses_after_sha256": _sha256(active),
        "pending_hypotheses_before_sha256": _sha256(
            dict(pending_hypotheses_payload)
        ),
        "pending_hypotheses_after_sha256": (
            None if pending_after is None else _sha256(pending_after)
        ),
        "pending_file_should_be_removed": pending_after is None,
        "requires_explicit_apply": True,
        "auto_activate": False,
        "auto_modify_strategy": False,
    }
    report["evidence_hash"] = _sha256(report)
    return ComputableActivationBundle(
        catalog_payload=catalog,
        active_hypotheses_payload=active,
        pending_hypotheses_payload=pending_after,
        report=report,
    )


__all__ = [
    "ComputableActivationBundle",
    "build_computable_activation_bundle",
    "build_computable_activation_decision",
    "evaluate_computable_activation_readiness",
]
