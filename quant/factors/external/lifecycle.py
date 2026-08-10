"""外部候选生命周期证据对账；绝不产生正式晋升。"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import yaml

from .catalog import (
    CandidateFactor,
    ExternalFactorCatalog,
    candidate_research_identity_sha256,
)

LIFECYCLE_EVIDENCE_SCHEMA_VERSION = 1
_RECONCILABLE_STATES = {
    "computable",
    "validated",
    "bench_candidate",
    "admission_evaluated",
}


def _sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"缺少生命周期证据: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"生命周期证据必须是 JSON object: {path}")
    return payload


def _artifact_sha(
    run_card: Mapping[str, Any], path: Path, *, repo_root: Path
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


def _config_sha(run_card: Mapping[str, Any], suffix: str) -> str | None:
    for row in run_card.get("config", {}).get("files", []):
        path = str(row.get("path", "")).replace("\\", "/")
        if path == suffix or path.endswith(f"/{suffix}"):
            return str(row.get("sha256", ""))
    return None


@dataclass(frozen=True)
class LifecycleEvidence:
    report: dict[str, Any]

    @property
    def eligible(self) -> bool:
        return bool(self.report["eligible"])

    @property
    def blockers(self) -> tuple[str, ...]:
        return tuple(map(str, self.report["blockers"]))


def evaluate_lifecycle_evidence(
    *,
    catalog: ExternalFactorCatalog,
    bench_dir: str | Path,
    repo_root: str | Path,
    strategy_path: str | Path,
) -> LifecycleEvidence:
    """验证完整 Candidate Bench，并规划最高到 admission_evaluated。"""
    root = Path(repo_root).resolve()
    bench = Path(bench_dir).resolve()
    strategy = Path(strategy_path).resolve()
    run_card = _read_json(bench / "latest_run_card.json")
    paths = {
        "validation": bench / "validation" / "candidate_validation_report.json",
        "screening": bench / "screening" / "candidate_screen_report.json",
        "alpha_bench": bench / "alpha_bench" / "alpha_bench_report.json",
        "zoo": bench / "candidate_alpha_zoo_snapshot.json",
        "hypotheses": bench / "candidate_hypothesis_snapshot.json",
        "exposure": bench / "factor_exposure" / "factor_exposure_report.json",
        "decay": bench / "decay_monitor" / "decay_monitor_report.json",
    }
    payloads = {name: _read_json(path) for name, path in paths.items()}
    blockers: list[str] = []
    run_id = str(run_card.get("run_id", ""))
    if run_card.get("status") != "succeeded":
        blockers.append("candidate_bench_run_not_succeeded")
    if run_card.get("run_type") != "candidate_bench":
        blockers.append("wrong_run_card_type")
    resolved = run_card.get("config", {}).get("resolved", {})
    if resolved.get("formal_strategy_modified") is not False:
        blockers.append("bench_strategy_boundary_invalid")
    if resolved.get("auto_promote") is not False:
        blockers.append("bench_auto_promote_boundary_invalid")

    artifact_checks: dict[str, Any] = {}
    for name, path in paths.items():
        current = _file_sha256(path)
        frozen = _artifact_sha(run_card, path, repo_root=root)
        artifact_checks[name] = {
            "path": path.relative_to(root).as_posix(),
            "current_sha256": current,
            "run_card_sha256": frozen,
        }
        if not frozen or current != frozen:
            blockers.append(f"{name}_artifact_not_frozen_or_changed")

    frozen_zoo = payloads["zoo"]
    frozen_rows = frozen_zoo.get("factors")
    if not isinstance(frozen_rows, list) or not frozen_rows:
        blockers.append("candidate_zoo_snapshot_empty_or_invalid")
        frozen_rows = []
    factor_refs = tuple(
        sorted(str(row.get("factor_ref", "")) for row in frozen_rows)
    )

    current_snapshot = catalog.snapshot()
    current_catalog_payload = yaml.safe_load(
        catalog.path.read_text(encoding="utf-8")
    )
    if not isinstance(current_catalog_payload, Mapping):
        raise ValueError("external factor catalog must be a mapping")
    frozen_snapshot = resolved.get("catalog_snapshot", {})
    try:
        current_identity = candidate_research_identity_sha256(
            current_snapshot,
            factor_refs=factor_refs,
        )
        frozen_identity = candidate_research_identity_sha256(
            frozen_snapshot,
            factor_refs=factor_refs,
        )
    except ValueError:
        current_identity = None
        frozen_identity = None
    if not current_identity or frozen_identity != current_identity:
        blockers.append("catalog_research_identity_changed_since_bench")

    current_strategy_sha = _file_sha256(strategy) if strategy.is_file() else None
    frozen_strategy_sha = _config_sha(run_card, "config/strategy.yaml")
    if not frozen_strategy_sha or current_strategy_sha != frozen_strategy_sha:
        blockers.append("formal_strategy_changed_since_bench")

    try:
        current_zoo = catalog.build_zoo(factor_refs)
        current_zoo_hash = current_zoo.snapshot()["zoo_hash"]
    except (KeyError, ValueError):
        current_zoo = None
        current_zoo_hash = None
        blockers.append("bench_factor_missing_from_current_candidate_zoo")
    if current_zoo_hash != frozen_zoo.get("zoo_hash"):
        blockers.append("candidate_zoo_changed_since_bench")

    alpha_rows = payloads["alpha_bench"].get("summary", [])
    alpha_by_output = {
        str(row.get("factor")): row
        for row in alpha_rows
        if isinstance(row, Mapping)
    }
    catalog_by_ref = {factor.factor_ref: factor for factor in catalog.factors}
    rows: list[dict[str, Any]] = []
    for frozen in frozen_rows:
        factor_ref = str(frozen.get("factor_ref", ""))
        factor = catalog_by_ref.get(factor_ref)
        admission = frozen.get("admission")
        if factor is None:
            blockers.append(f"factor_missing:{factor_ref}")
            continue
        if factor.lifecycle_status not in _RECONCILABLE_STATES:
            blockers.append(
                f"lifecycle_not_reconcilable:{factor_ref}:{factor.lifecycle_status}"
            )
        if not isinstance(admission, Mapping):
            blockers.append(f"admission_record_missing:{factor_ref}")
            continue
        if admission.get("bench_run_id") != run_id:
            blockers.append(f"admission_run_id_mismatch:{factor_ref}")
        if admission.get("factor_ref") != factor_ref:
            blockers.append(f"admission_factor_ref_mismatch:{factor_ref}")
        parameters_sha256 = (
            current_zoo.parameter_hash(factor_ref)
            if current_zoo is not None
            else None
        )
        if admission.get("parameters_sha256") != parameters_sha256:
            blockers.append(f"admission_parameters_mismatch:{factor_ref}")
        if admission.get("report_sha256") != artifact_checks["alpha_bench"][
            "current_sha256"
        ]:
            blockers.append(f"admission_report_hash_mismatch:{factor_ref}")
        alpha = alpha_by_output.get(factor.output_column)
        bench_state = str(admission.get("state", ""))
        if alpha is None or str(alpha.get("state", "")) != bench_state:
            blockers.append(f"alpha_summary_state_mismatch:{factor_ref}")
        rows.append(
            {
                "factor_ref": factor_ref,
                "output_column": factor.output_column,
                "parameters_sha256": parameters_sha256,
                "bench_state": bench_state,
                "current_lifecycle_status": factor.lifecycle_status,
                "target_lifecycle_status": "admission_evaluated",
                "transition_required": (
                    factor.lifecycle_status != "admission_evaluated"
                ),
            }
        )

    blockers = list(dict.fromkeys(blockers))
    report: dict[str, Any] = {
        "schema_version": LIFECYCLE_EVIDENCE_SCHEMA_VERSION,
        "candidate_bench_run_id": run_id,
        "current_catalog_hash": current_snapshot["catalog_hash"],
        "current_catalog_payload_sha256": _sha256(
            dict(current_catalog_payload)
        ),
        "current_research_identity_sha256": current_identity,
        "bench_research_identity_sha256": frozen_identity,
        "current_strategy_sha256": current_strategy_sha,
        "bench_strategy_sha256": frozen_strategy_sha,
        "candidate_zoo_hash": current_zoo_hash,
        "factors": rows,
        "eligible": not blockers,
        "blockers": blockers,
        "checks": {"artifacts": artifact_checks},
        "maximum_target_lifecycle": "admission_evaluated",
        "promoted_count": 0,
        "strategy_modified": False,
        "auto_promote": False,
        "requires_explicit_apply": True,
    }
    report["evidence_hash"] = _sha256(report)
    return LifecycleEvidence(report)


def build_lifecycle_catalog_payload(
    *,
    catalog_payload: Mapping[str, Any],
    evidence_report: Mapping[str, Any],
) -> dict[str, Any]:
    """根据已核验计划仅更新 lifecycle_status；不允许 promoted。"""
    evidence = deepcopy(dict(evidence_report))
    evidence_hash = evidence.pop("evidence_hash", None)
    if not evidence_hash or evidence_hash != _sha256(evidence):
        raise ValueError("lifecycle evidence_hash mismatch")
    if evidence.get("eligible") is not True or evidence.get("blockers") != []:
        raise ValueError("lifecycle evidence is not eligible")
    if evidence.get("maximum_target_lifecycle") != "admission_evaluated":
        raise ValueError("lifecycle target boundary is invalid")
    if evidence.get("promoted_count") != 0 or evidence.get("auto_promote") is not False:
        raise ValueError("lifecycle evidence promotion boundary is invalid")

    payload = deepcopy(dict(catalog_payload))
    factors = payload.get("factors")
    if not isinstance(factors, list):
        raise ValueError("catalog factors must be a list")
    parsed = [CandidateFactor.from_mapping(row) for row in factors]
    if _sha256(payload) != evidence.get("current_catalog_payload_sha256"):
        raise ValueError("catalog changed after lifecycle evidence")
    by_ref = {factor.factor_ref: index for index, factor in enumerate(parsed)}
    for transition in evidence.get("factors", []):
        factor_ref = str(transition.get("factor_ref", ""))
        if factor_ref not in by_ref:
            raise ValueError(f"catalog factor missing: {factor_ref}")
        index = by_ref[factor_ref]
        if parsed[index].lifecycle_status != transition.get(
            "current_lifecycle_status"
        ):
            raise ValueError(f"factor lifecycle changed: {factor_ref}")
        target = transition.get("target_lifecycle_status")
        if target != "admission_evaluated":
            raise ValueError("lifecycle payload cannot promote candidates")
        factors[index]["lifecycle_status"] = target
        CandidateFactor.from_mapping(factors[index])
    return payload


__all__ = [
    "LIFECYCLE_EVIDENCE_SCHEMA_VERSION",
    "LifecycleEvidence",
    "build_lifecycle_catalog_payload",
    "evaluate_lifecycle_evidence",
]
