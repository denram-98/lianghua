"""候选生命周期必须由冻结 Bench 证据驱动，且不得越级晋升。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import shutil
import sys

import yaml

from quant.factors.external import (
    build_lifecycle_catalog_payload,
    evaluate_lifecycle_evidence,
    load_external_factor_catalog,
)
from research.pipeline import reconcile_candidate_lifecycle as lifecycle_pipeline

CATALOG_PATH = Path("research/config/external_factors.yaml")
BENCH_DIR = Path("research/reports/candidates/bench")
FACTOR_ID = "external_vibe_corr_rewire_stability"


def _catalog_fixture(
    tmp_path: Path, *, lifecycle: str, change_formula: bool = False
):
    config = tmp_path / "research" / "config"
    config.mkdir(parents=True)
    shutil.copytree("research/config/notices", config / "notices")
    payload = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    factor = next(
        row for row in payload["factors"] if row["factor_id"] == FACTOR_ID
    )
    factor["lifecycle_status"] = lifecycle
    if change_formula:
        factor["description"] += " changed"
    path = config / "external_factors.yaml"
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return load_external_factor_catalog(path), path, payload


def _copy_bench_evidence(tmp_path: Path) -> Path:
    target = tmp_path / "research" / "reports" / "candidates" / "bench"
    paths = (
        "latest_run_card.json",
        "validation/candidate_validation_report.json",
        "screening/candidate_screen_report.json",
        "alpha_bench/alpha_bench_report.json",
        "candidate_alpha_zoo_snapshot.json",
        "candidate_hypothesis_snapshot.json",
        "factor_exposure/factor_exposure_report.json",
        "decay_monitor/decay_monitor_report.json",
    )
    for relative in paths:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(BENCH_DIR / relative, destination)
    strategy = tmp_path / "config" / "strategy.yaml"
    strategy.parent.mkdir(parents=True)
    shutil.copy2("config/strategy.yaml", strategy)
    return target


def test_current_catalog_is_fully_reconciled_without_promotion() -> None:
    evidence = evaluate_lifecycle_evidence(
        catalog=load_external_factor_catalog(CATALOG_PATH),
        bench_dir=BENCH_DIR,
        repo_root=".",
        strategy_path="config/strategy.yaml",
    )

    assert evidence.eligible is True
    assert evidence.blockers == ()
    assert len(evidence.report["factors"]) == 10
    assert not any(
        row["transition_required"] for row in evidence.report["factors"]
    )
    assert evidence.report["maximum_target_lifecycle"] == (
        "admission_evaluated"
    )
    assert evidence.report["promoted_count"] == 0
    assert evidence.report["auto_promote"] is False
    assert evidence.report["strategy_modified"] is False


def test_computable_candidate_can_advance_only_to_admission_evaluated(
    tmp_path: Path,
) -> None:
    catalog, _, payload = _catalog_fixture(
        tmp_path, lifecycle="computable"
    )
    evidence = evaluate_lifecycle_evidence(
        catalog=catalog,
        bench_dir=BENCH_DIR,
        repo_root=".",
        strategy_path="config/strategy.yaml",
    )

    assert evidence.eligible is True
    corr = next(
        row for row in evidence.report["factors"] if FACTOR_ID in row["factor_ref"]
    )
    assert corr["current_lifecycle_status"] == "computable"
    assert corr["target_lifecycle_status"] == "admission_evaluated"
    assert corr["transition_required"] is True

    updated = build_lifecycle_catalog_payload(
        catalog_payload=payload,
        evidence_report=evidence.report,
    )
    updated_corr = next(
        row for row in updated["factors"] if row["factor_id"] == FACTOR_ID
    )
    assert updated_corr["lifecycle_status"] == "admission_evaluated"
    assert all(row["lifecycle_status"] != "promoted" for row in updated["factors"])


def test_formula_drift_blocks_lifecycle_reconciliation(tmp_path: Path) -> None:
    catalog, _, _ = _catalog_fixture(
        tmp_path,
        lifecycle="computable",
        change_formula=True,
    )

    evidence = evaluate_lifecycle_evidence(
        catalog=catalog,
        bench_dir=BENCH_DIR,
        repo_root=".",
        strategy_path="config/strategy.yaml",
    )

    assert evidence.eligible is False
    assert "catalog_research_identity_changed_since_bench" in evidence.blockers
    assert "candidate_zoo_changed_since_bench" in evidence.blockers


def test_tampered_frozen_artifact_blocks_lifecycle_reconciliation(
    tmp_path: Path,
) -> None:
    bench = _copy_bench_evidence(tmp_path)
    alpha = bench / "alpha_bench" / "alpha_bench_report.json"
    alpha.write_text(
        alpha.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )

    evidence = evaluate_lifecycle_evidence(
        catalog=load_external_factor_catalog(CATALOG_PATH),
        bench_dir=bench,
        repo_root=tmp_path,
        strategy_path=tmp_path / "config" / "strategy.yaml",
    )

    assert evidence.eligible is False
    assert "alpha_bench_artifact_not_frozen_or_changed" in evidence.blockers
    assert any(
        blocker.startswith("admission_report_hash_mismatch")
        for blocker in evidence.blockers
    )


def test_tampered_lifecycle_plan_cannot_be_applied() -> None:
    catalog = load_external_factor_catalog(CATALOG_PATH)
    evidence = evaluate_lifecycle_evidence(
        catalog=catalog,
        bench_dir=BENCH_DIR,
        repo_root=".",
        strategy_path="config/strategy.yaml",
    )
    payload = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    tampered = deepcopy(evidence.report)
    tampered["maximum_target_lifecycle"] = "promoted"

    try:
        build_lifecycle_catalog_payload(
            catalog_payload=payload,
            evidence_report=tampered,
        )
    except ValueError as exc:
        assert "evidence_hash mismatch" in str(exc)
    else:
        raise AssertionError("tampered lifecycle evidence must fail closed")


def test_lifecycle_cli_explicitly_applies_without_promoting_or_strategy_change(
    tmp_path: Path, monkeypatch
) -> None:
    _, catalog_path, _ = _catalog_fixture(
        tmp_path, lifecycle="computable"
    )
    bench = _copy_bench_evidence(tmp_path)
    strategy = tmp_path / "config" / "strategy.yaml"
    strategy_before = strategy.read_bytes()
    report = tmp_path / "lifecycle_plan.json"
    application = tmp_path / "lifecycle_application.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "reconcile_candidate_lifecycle.py",
            "--repo-root",
            str(tmp_path),
            "--catalog",
            str(catalog_path),
            "--bench-dir",
            str(bench),
            "--strategy",
            str(strategy),
            "--output",
            str(report),
            "--application-output",
            str(application),
            "--apply",
        ],
    )

    lifecycle_pipeline.main()

    updated = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    corr = next(
        row for row in updated["factors"] if row["factor_id"] == FACTOR_ID
    )
    assert corr["lifecycle_status"] == "admission_evaluated"
    assert all(row["lifecycle_status"] != "promoted" for row in updated["factors"])
    assert strategy.read_bytes() == strategy_before
    assert report.is_file()
    assert application.is_file()
