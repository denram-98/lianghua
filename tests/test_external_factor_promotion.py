"""外部候选晋升证据门禁与显式人工决策。"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest

from quant.factors import FactorAdmissionRecord
from quant.factors.external.catalog import (
    ExternalFactorCatalog,
    load_external_factor_catalog,
)
from quant.factors.external.promotion import (
    PromotionEvidence,
    evaluate_promotion_evidence,
    write_promotion_decision,
)
from research.pipeline.prepare_candidate_promotion import _output_paths


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def _evidence_fixture(
    tmp_path: Path,
    *,
    lifecycle: str = "bench_candidate",
) -> tuple[ExternalFactorCatalog, Path, Path, str]:
    original = load_external_factor_catalog(
        "research/config/external_factors.yaml"
    )
    factor = replace(original.factors[0], lifecycle_status=lifecycle)
    catalog = ExternalFactorCatalog(
        path=original.path,
        sources=original.sources,
        factors=(factor,),
    )
    repo = tmp_path / "repo"
    strategy = repo / "config" / "strategy.yaml"
    strategy.parent.mkdir(parents=True)
    strategy.write_text("schema_version: 1\n", encoding="utf-8")
    bench = repo / "research" / "reports" / "candidates" / "bench"
    run_id = "fixture-candidate-bench"
    zoo = catalog.build_zoo()
    parameters = zoo.parameter_hash(factor.factor_ref)

    alpha_path = bench / "alpha_bench" / "alpha_bench_report.json"
    _write_json(
        alpha_path,
        {
            "schema_version": 1,
            "all_admitted": True,
            "validity_issues": [],
            "summary": [
                {"factor": factor.output_column, "state": "admitted"}
            ],
        },
    )
    alpha_sha = _sha(alpha_path)
    admission = FactorAdmissionRecord(
        factor_ref=factor.factor_ref,
        output_column=factor.output_column,
        parameters_sha256=parameters,
        state="admitted",
        bench_run_id=run_id,
        policy_sha256="a" * 64,
        report_sha256=alpha_sha,
    )
    zoo_path = bench / "candidate_alpha_zoo_snapshot.json"
    zoo.write_snapshot(zoo_path, admissions=(admission,))

    hypothesis_path = bench / "candidate_hypothesis_snapshot.json"
    _write_json(
        hypothesis_path,
        {
            "schema_version": 1,
            "hypotheses": [
                {
                    "registration_mode": "prospective",
                    "outcome": "supported",
                    "experiment": {
                        "run_id": run_id,
                        "factor_evidence": [
                            {
                                "factor_ref": factor.factor_ref,
                                "output_column": factor.output_column,
                                "parameters_sha256": parameters,
                                "bench_state": "admitted",
                            }
                        ],
                    },
                }
            ],
        },
    )
    exposure_path = (
        bench / "factor_exposure" / "factor_exposure_report.json"
    )
    _write_json(
        exposure_path,
        {
            "schema_version": 1,
            "run_id": run_id,
            "overall_state": "reviewed",
            "validity_issues": [],
            "factor_instances": [
                {
                    "factor_ref": factor.factor_ref,
                    "output_column": factor.output_column,
                    "parameters_sha256": parameters,
                }
            ],
            "pairs": [],
        },
    )
    decay_path = bench / "decay_monitor" / "decay_monitor_report.json"
    _write_json(
        decay_path,
        {
            "schema_version": 1,
            "run_id": run_id,
            "overall_state": "complete",
            "decay_state": "healthy",
            "validity_issues": [],
            "status": [
                {
                    "subject_ref": factor.factor_ref,
                    "parameters_sha256": parameters,
                    "state": "healthy",
                }
            ],
        },
    )
    evidence_paths = (
        zoo_path,
        hypothesis_path,
        alpha_path,
        exposure_path,
        decay_path,
    )
    run_card = {
        "schema_version": 1,
        "run_id": run_id,
        "run_type": "candidate_bench",
        "status": "succeeded",
        "config": {
            "resolved": {
                "formal_strategy_modified": False,
                "auto_promote": False,
                "catalog_snapshot": catalog.snapshot(),
            },
            "files": [
                {
                    "path": "config/strategy.yaml",
                    "exists": True,
                    "sha256": _sha(strategy),
                }
            ],
        },
        "artifacts": [
            {
                "source_path": path.relative_to(repo).as_posix(),
                "exists": True,
                "sha256": _sha(path),
            }
            for path in evidence_paths
        ],
    }
    _write_json(bench / "latest_run_card.json", run_card)
    return catalog, repo, bench, factor.factor_ref


def test_eligible_evidence_allows_record_but_never_changes_strategy(
    tmp_path: Path,
) -> None:
    catalog, repo, bench, factor_ref = _evidence_fixture(tmp_path)
    strategy = repo / "config" / "strategy.yaml"
    before = strategy.read_bytes()

    evidence = evaluate_promotion_evidence(
        factor_ref=factor_ref,
        catalog=catalog,
        bench_dir=bench,
        repo_root=repo,
        strategy_path=strategy,
    )
    decision_path = write_promotion_decision(
        tmp_path / "decision.json",
        evidence=evidence,
        decision="approve",
        decided_by="fixture_user",
        rationale="完整证据已经人工复核。",
    )

    assert evidence.eligible is True
    decision = json.loads(decision_path.read_text(encoding="utf-8"))
    assert decision["decision"] == "approve"
    assert decision["strategy_modified"] is False
    assert decision["auto_promote"] is False
    assert strategy.read_bytes() == before


def test_drift_or_unready_lifecycle_blocks_approval(tmp_path: Path) -> None:
    catalog, repo, bench, factor_ref = _evidence_fixture(
        tmp_path,
        lifecycle="computable",
    )
    strategy = repo / "config" / "strategy.yaml"
    strategy.write_text("schema_version: 2\n", encoding="utf-8")

    evidence = evaluate_promotion_evidence(
        factor_ref=factor_ref,
        catalog=catalog,
        bench_dir=bench,
        repo_root=repo,
        strategy_path=strategy,
    )

    assert evidence.eligible is False
    assert "lifecycle_not_ready_for_promotion_review" in evidence.blockers
    assert "formal_strategy_changed_since_bench" in evidence.blockers
    try:
        write_promotion_decision(
            tmp_path / "forbidden.json",
            evidence=evidence,
            decision="approve",
            decided_by="fixture_user",
            rationale="should fail",
        )
    except ValueError as error:
        assert "不能批准" in str(error)
    else:
        raise AssertionError("blocked evidence must not be approved")
    assert not (tmp_path / "forbidden.json").exists()


def test_lifecycle_only_change_preserves_frozen_research_evidence(
    tmp_path: Path,
) -> None:
    catalog, repo, bench, factor_ref = _evidence_fixture(tmp_path)
    advanced_factor = replace(
        catalog.factors[0], lifecycle_status="admission_evaluated"
    )
    advanced_catalog = ExternalFactorCatalog(
        path=catalog.path,
        sources=catalog.sources,
        factors=(advanced_factor,),
    )

    evidence = evaluate_promotion_evidence(
        factor_ref=factor_ref,
        catalog=advanced_catalog,
        bench_dir=bench,
        repo_root=repo,
        strategy_path=repo / "config" / "strategy.yaml",
    )

    assert evidence.eligible is True
    assert evidence.report["checks"]["catalog"][
        "lifecycle_only_change"
    ] is True


def test_unrelated_imported_candidate_does_not_pollute_frozen_evidence(
    tmp_path: Path,
) -> None:
    catalog, repo, bench, factor_ref = _evidence_fixture(tmp_path)
    full_catalog = load_external_factor_catalog(
        "research/config/external_factors.yaml"
    )
    activated = next(
        factor
        for factor in full_catalog.factors
        if factor.factor_ref
        == "external_vibe_long_term_reversal@1.0.0"
    )
    imported = replace(
        activated,
        version="0.1.0",
        adapter=None,
        proposed_adapter="vibe_long_term_reversal",
        proposed_version="1.0.0",
        review_blockers=(
            "local_adapter_binding_pending",
            "computable_upgrade_requires_human_approval",
        ),
        lifecycle_status="imported",
    )
    expanded = ExternalFactorCatalog(
        path=catalog.path,
        sources=catalog.sources,
        factors=(*catalog.factors, imported),
    )

    evidence = evaluate_promotion_evidence(
        factor_ref=factor_ref,
        catalog=expanded,
        bench_dir=bench,
        repo_root=repo,
        strategy_path=repo / "config" / "strategy.yaml",
    )

    assert evidence.eligible is True
    assert "catalog_changed_since_bench" not in evidence.blockers


def test_formula_change_still_invalidates_frozen_bench_evidence(
    tmp_path: Path,
) -> None:
    catalog, repo, bench, factor_ref = _evidence_fixture(tmp_path)
    changed_factor = replace(
        catalog.factors[0],
        description=catalog.factors[0].description + " changed",
        lifecycle_status="admission_evaluated",
    )
    changed_catalog = ExternalFactorCatalog(
        path=catalog.path,
        sources=catalog.sources,
        factors=(changed_factor,),
    )

    evidence = evaluate_promotion_evidence(
        factor_ref=factor_ref,
        catalog=changed_catalog,
        bench_dir=bench,
        repo_root=repo,
        strategy_path=repo / "config" / "strategy.yaml",
    )

    assert evidence.eligible is False
    assert "catalog_changed_since_bench" in evidence.blockers


def test_promotion_records_are_integrity_checked_and_append_only(
    tmp_path: Path,
) -> None:
    catalog, repo, bench, factor_ref = _evidence_fixture(tmp_path)
    evidence = evaluate_promotion_evidence(
        factor_ref=factor_ref,
        catalog=catalog,
        bench_dir=bench,
        repo_root=repo,
        strategy_path=repo / "config" / "strategy.yaml",
    )
    evidence_path = tmp_path / "promotion.evidence.json"
    decision_path = tmp_path / "promotion.decision.json"

    assert evidence.write(evidence_path) == evidence_path
    assert evidence.write(evidence_path) == evidence_path
    write_promotion_decision(
        decision_path,
        evidence=evidence,
        decision="approve",
        decided_by="fixture_user",
        rationale="Frozen evidence reviewed.",
    )

    with pytest.raises(ValueError, match="决策已存在"):
        write_promotion_decision(
            decision_path,
            evidence=evidence,
            decision="reject",
            decided_by="second_user",
            rationale="Must not overwrite the first decision.",
        )

    tampered_report = dict(evidence.report)
    tampered_report["eligible"] = False
    tampered = PromotionEvidence(tampered_report)
    with pytest.raises(ValueError, match="evidence_sha256 mismatch"):
        tampered.write(tmp_path / "tampered.evidence.json")
    with pytest.raises(ValueError, match="evidence_sha256 mismatch"):
        write_promotion_decision(
            tmp_path / "tampered.decision.json",
            evidence=tampered,
            decision="reject",
            decided_by="fixture_user",
            rationale="Tampered evidence must never be signed.",
        )
    assert not (tmp_path / "tampered.decision.json").exists()


def test_promotion_output_paths_are_factor_and_bench_run_scoped(
    tmp_path: Path,
) -> None:
    evidence_path, decision_path = _output_paths(
        tmp_path,
        factor_ref="external_demo@1.0.0",
        bench_run_id="20260806T010203Z-candidate_bench-demo",
    )

    assert evidence_path.name == (
        "external_demo__1.0.0__"
        "20260806T010203Z-candidate_bench-demo.evidence.json"
    )
    assert decision_path.name == (
        "external_demo__1.0.0__"
        "20260806T010203Z-candidate_bench-demo.decision.json"
    )
