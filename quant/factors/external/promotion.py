"""外部候选晋升证据门禁；只生成决策记录，永不修改正式策略。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from quant.ops.run_safety import atomic_write_json

from .catalog import (
    ExternalFactorCatalog,
    candidate_research_identity_sha256,
)

PROMOTION_SCHEMA_VERSION = 1
_ELIGIBLE_LIFECYCLES = {"bench_candidate", "admission_evaluated"}


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"缺少晋升证据: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"晋升证据必须是 JSON object: {path}")
    return payload


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _config_sha(run_card: Mapping[str, Any], suffix: str) -> str | None:
    files = run_card.get("config", {}).get("files", [])
    for row in files:
        path = str(row.get("path", "")).replace("\\", "/")
        if path == suffix or path.endswith(f"/{suffix}"):
            return str(row.get("sha256", ""))
    return None


def _artifact_sha(
    run_card: Mapping[str, Any],
    path: Path,
    *,
    repo_root: Path,
) -> str | None:
    try:
        expected = path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return None
    for row in run_card.get("artifacts", []):
        source = str(row.get("source_path", "")).replace("\\", "/")
        if source == expected and row.get("exists") is True:
            return str(row.get("sha256", ""))
    return None


def _matching_rows(
    rows: Any,
    *,
    factor_ref: str,
    output_column: str,
    parameters_sha256: str,
) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    return [
        row
        for row in rows
        if isinstance(row, dict)
        and str(row.get("factor_ref", "")) == factor_ref
        and str(row.get("output_column", "")) == output_column
        and str(row.get("parameters_sha256", "")) == parameters_sha256
    ]


@dataclass(frozen=True)
class PromotionEvidence:
    """一次候选晋升证据评估。"""

    report: dict[str, Any]

    @property
    def eligible(self) -> bool:
        return bool(self.report["eligible"])

    @property
    def blockers(self) -> tuple[str, ...]:
        return tuple(map(str, self.report["blockers"]))

    def verify_integrity(self) -> None:
        payload = dict(self.report)
        expected = payload.pop("evidence_sha256", None)
        if not expected or expected != _canonical_sha256(payload):
            raise ValueError("promotion evidence_sha256 mismatch")

    def write(self, path: str | Path) -> Path:
        self.verify_integrity()
        target = Path(path)
        if target.exists():
            existing = _read_json(target)
            if existing == self.report:
                return target
            raise ValueError(f"晋升证据目标已存在且内容不同，拒绝覆盖: {target}")
        atomic_write_json(target, self.report)
        return target


def evaluate_promotion_evidence(
    *,
    factor_ref: str,
    catalog: ExternalFactorCatalog,
    bench_dir: str | Path,
    repo_root: str | Path,
    strategy_path: str | Path,
) -> PromotionEvidence:
    """复核完整候选证据包；任何不一致都形成阻断项。"""
    root = Path(repo_root).resolve()
    bench = Path(bench_dir).resolve()
    strategy = Path(strategy_path).resolve()
    run_card_path = bench / "latest_run_card.json"
    paths = {
        "zoo": bench / "candidate_alpha_zoo_snapshot.json",
        "hypotheses": bench / "candidate_hypothesis_snapshot.json",
        "alpha_bench": bench / "alpha_bench" / "alpha_bench_report.json",
        "exposure": (
            bench / "factor_exposure" / "factor_exposure_report.json"
        ),
        "decay": bench / "decay_monitor" / "decay_monitor_report.json",
    }
    run_card = _read_json(run_card_path)
    payloads = {name: _read_json(path) for name, path in paths.items()}
    blockers: list[str] = []
    checks: dict[str, Any] = {}

    try:
        factor = next(
            item for item in catalog.factors if item.factor_ref == factor_ref
        )
    except StopIteration:
        raise KeyError(f"外部目录不存在候选: {factor_ref}") from None
    if factor.adapter is None:
        blockers.append("candidate_has_no_local_adapter")
    if factor.lifecycle_status not in _ELIGIBLE_LIFECYCLES:
        blockers.append("lifecycle_not_ready_for_promotion_review")
    if factor.allowed_in_strategy:
        blockers.append("candidate_catalog_strategy_boundary_breached")

    zoo = catalog.build_zoo([factor_ref])
    parameters_sha256 = zoo.parameter_hash(factor_ref)
    current_catalog_snapshot = catalog.snapshot()
    catalog_hash = current_catalog_snapshot["catalog_hash"]
    run_id = str(run_card.get("run_id", ""))
    checks["run_card"] = {
        "run_id": run_id,
        "status": run_card.get("status"),
        "run_type": run_card.get("run_type"),
    }
    if run_card.get("status") != "succeeded":
        blockers.append("candidate_bench_run_not_succeeded")
    if run_card.get("run_type") != "candidate_bench":
        blockers.append("wrong_run_card_type")
    resolved = run_card.get("config", {}).get("resolved", {})
    if resolved.get("formal_strategy_modified") is not False:
        blockers.append("bench_did_not_assert_strategy_isolation")
    if resolved.get("auto_promote") is not False:
        blockers.append("bench_auto_promote_boundary_breached")
    frozen_catalog_snapshot = resolved.get("catalog_snapshot", {})
    frozen_catalog = frozen_catalog_snapshot.get("catalog_hash")
    current_research_identity = candidate_research_identity_sha256(
        current_catalog_snapshot,
        factor_refs=(factor_ref,),
    )
    try:
        frozen_research_identity = candidate_research_identity_sha256(
            frozen_catalog_snapshot,
            factor_refs=(factor_ref,),
        )
    except ValueError:
        frozen_research_identity = None
    checks["catalog"] = {
        "current_catalog_hash": catalog_hash,
        "bench_catalog_hash": frozen_catalog,
        "current_research_identity_sha256": current_research_identity,
        "bench_research_identity_sha256": frozen_research_identity,
        "lifecycle_only_change": (
            frozen_catalog != catalog_hash
            and frozen_research_identity == current_research_identity
        ),
    }
    if (
        frozen_catalog != catalog_hash
        and frozen_research_identity != current_research_identity
    ):
        blockers.append("catalog_changed_since_bench")

    if not strategy.is_file():
        blockers.append("formal_strategy_file_missing")
        current_strategy_sha = None
    else:
        current_strategy_sha = _file_sha256(strategy)
    frozen_strategy_sha = _config_sha(run_card, "config/strategy.yaml")
    checks["strategy"] = {
        "current_sha256": current_strategy_sha,
        "bench_sha256": frozen_strategy_sha,
        "modified": False,
    }
    if not frozen_strategy_sha or current_strategy_sha != frozen_strategy_sha:
        blockers.append("formal_strategy_changed_since_bench")

    artifact_hashes: dict[str, Any] = {}
    for name, path in paths.items():
        current = _file_sha256(path)
        frozen = _artifact_sha(run_card, path, repo_root=root)
        artifact_hashes[name] = {
            "path": path.relative_to(root).as_posix(),
            "current_sha256": current,
            "run_card_sha256": frozen,
        }
        if not frozen or current != frozen:
            blockers.append(f"{name}_artifact_not_frozen_or_changed")
    checks["artifacts"] = artifact_hashes

    zoo_rows = [
        row
        for row in payloads["zoo"].get("factors", [])
        if row.get("factor_ref") == factor_ref
    ]
    if len(zoo_rows) != 1:
        blockers.append("factor_missing_or_duplicated_in_zoo_snapshot")
        zoo_row: dict[str, Any] = {}
    else:
        zoo_row = zoo_rows[0]
    admission = zoo_row.get("admission") or {}
    if zoo_row.get("parameters_sha256") != parameters_sha256:
        blockers.append("factor_parameters_changed_since_bench")
    if zoo_row.get("classification") != "admitted":
        blockers.append("alpha_bench_not_admitted")
    if admission.get("bench_run_id") != run_id:
        blockers.append("admission_run_id_mismatch")
    if admission.get("report_sha256") != artifact_hashes[
        "alpha_bench"
    ]["current_sha256"]:
        blockers.append("admission_report_hash_mismatch")

    alpha = payloads["alpha_bench"]
    alpha_rows = [
        row
        for row in alpha.get("summary", [])
        if row.get("factor") == factor.output_column
    ]
    if len(alpha_rows) != 1 or alpha_rows[0].get("state") != "admitted":
        blockers.append("alpha_bench_summary_not_admitted")
    if alpha.get("validity_issues"):
        blockers.append("alpha_bench_has_validity_issues")

    hypothesis_matches: list[dict[str, Any]] = []
    for row in payloads["hypotheses"].get("hypotheses", []):
        experiment = row.get("experiment", {})
        evidence = _matching_rows(
            experiment.get("factor_evidence", []),
            factor_ref=factor_ref,
            output_column=factor.output_column,
            parameters_sha256=parameters_sha256,
        )
        if evidence:
            hypothesis_matches.append(row)
    supported = [
        row
        for row in hypothesis_matches
        if row.get("outcome") == "supported"
        or (
            row.get("outcome") == "retrospective"
            and row.get("counterfactual_outcome") == "supported"
        )
    ]
    if not supported:
        blockers.append("registered_hypothesis_not_supported")
    if any(
        row.get("experiment", {}).get("run_id") != run_id
        for row in supported
    ):
        blockers.append("hypothesis_run_id_mismatch")

    exposure = payloads["exposure"]
    if exposure.get("run_id") != run_id:
        blockers.append("factor_exposure_run_id_mismatch")
    if exposure.get("overall_state") != "reviewed":
        blockers.append("factor_exposure_not_reviewed")
    if exposure.get("validity_issues"):
        blockers.append("factor_exposure_has_validity_issues")
    exposure_instances = _matching_rows(
        exposure.get("factor_instances", []),
        factor_ref=factor_ref,
        output_column=factor.output_column,
        parameters_sha256=parameters_sha256,
    )
    if len(exposure_instances) != 1:
        blockers.append("factor_exposure_instance_mismatch")
    for pair in exposure.get("pairs", []):
        if (
            pair.get("left_factor_ref") == factor_ref
            and pair.get("left_redundant_candidate") is True
        ) or (
            pair.get("right_factor_ref") == factor_ref
            and pair.get("right_redundant_candidate") is True
        ):
            blockers.append("factor_flagged_as_redundant_candidate")
            break

    decay = payloads["decay"]
    if decay.get("run_id") != run_id:
        blockers.append("decay_monitor_run_id_mismatch")
    if decay.get("overall_state") != "complete":
        blockers.append("decay_monitor_not_complete")
    if decay.get("decay_state") != "healthy":
        blockers.append("decay_monitor_not_healthy")
    if decay.get("validity_issues"):
        blockers.append("decay_monitor_has_validity_issues")
    decay_status = [
        row
        for row in decay.get("status", [])
        if row.get("subject_ref") == factor_ref
    ]
    if len(decay_status) != 1 or decay_status[0].get("state") != "healthy":
        blockers.append("factor_decay_status_not_healthy")

    blockers = list(dict.fromkeys(blockers))
    report: dict[str, Any] = {
        "schema_version": PROMOTION_SCHEMA_VERSION,
        "factor_ref": factor_ref,
        "output_column": factor.output_column,
        "parameters_sha256": parameters_sha256,
        "catalog_hash": catalog_hash,
        "candidate_bench_run_id": run_id,
        "hypothesis_modes": sorted(
            {str(row.get("registration_mode")) for row in supported}
        ),
        "eligible": not blockers,
        "blockers": blockers,
        "checks": checks,
        "strategy_modified": False,
        "auto_promote": False,
        "next_step": "explicit_human_decision_required",
    }
    report["evidence_sha256"] = _canonical_sha256(report)
    return PromotionEvidence(report)


def write_promotion_decision(
    path: str | Path,
    *,
    evidence: PromotionEvidence,
    decision: str,
    decided_by: str,
    rationale: str,
) -> Path:
    """写出明确人工决策；批准也不会修改 Strategy Specification。"""
    evidence.verify_integrity()
    normalized = str(decision).strip().lower()
    if normalized not in {"approve", "reject"}:
        raise ValueError("decision 必须是 approve/reject")
    actor = str(decided_by).strip()
    reason = str(rationale).strip()
    if not actor or not reason:
        raise ValueError("decided_by 和 rationale 不能为空")
    if normalized == "approve" and not evidence.eligible:
        raise ValueError(
            "存在晋升阻断项，不能批准: " + ", ".join(evidence.blockers)
        )
    payload: dict[str, Any] = {
        "schema_version": PROMOTION_SCHEMA_VERSION,
        "factor_ref": evidence.report["factor_ref"],
        "parameters_sha256": evidence.report["parameters_sha256"],
        "evidence_sha256": evidence.report["evidence_sha256"],
        "decision": normalized,
        "decided_by": actor,
        "rationale": reason,
        "decided_at": datetime.now(timezone.utc).isoformat(),
        "strategy_modified": False,
        "auto_promote": False,
        "next_step": (
            "manual_strategy_specification_change_and_full_regression"
            if normalized == "approve"
            else "keep_as_external_candidate"
        ),
    }
    payload["decision_sha256"] = _canonical_sha256(payload)
    target = Path(path)
    if target.exists():
        raise ValueError(f"人工晋升决策已存在，拒绝覆盖: {target}")
    atomic_write_json(target, payload)
    return target


__all__ = [
    "PROMOTION_SCHEMA_VERSION",
    "PromotionEvidence",
    "evaluate_promotion_evidence",
    "write_promotion_decision",
]
