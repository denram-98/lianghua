"""固定上游 commit 的安全候选发现与导入草案。"""
from __future__ import annotations

from copy import deepcopy
import json
import hashlib
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from quant.factors.external.catalog import (
    CandidateAttribution,
    CandidateFactor,
    CandidateSource,
    ExternalFactorCatalog,
    load_external_factor_catalog,
)
from quant.factors.external.discovery import (
    build_import_bundle,
    build_import_draft,
    discover_vibe_trading,
    discover_review_manifest,
    verify_attribution_checkout,
    write_discovery,
)
from research.pipeline import apply_candidate_import as import_pipeline
from research.pipeline import discover_external_factors as discover_pipeline


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def _upstream(tmp_path: Path) -> tuple[Path, CandidateSource]:
    root = tmp_path / "vibe"
    factor_dir = root / "agent" / "src" / "factors" / "zoo" / "academic"
    factor_dir.mkdir(parents=True)
    (root / "LICENSE").write_text("MIT test fixture\n", encoding="utf-8")
    (factor_dir / "demo.py").write_text(
        """
__alpha_meta__ = {
    "id": "academic_demo",
    "nickname": "Demo factor",
    "theme": ["momentum"],
    "formula_latex": "close / ts_max(close, 20)",
    "columns_required": ["close"],
    "frequency": ["1d"],
    "min_warmup_bars": 20,
}

raise RuntimeError("discovery must never execute this module")
""".lstrip(),
        encoding="utf-8",
    )
    _git(root, "init")
    _git(root, "config", "user.email", "fixture@example.com")
    _git(root, "config", "user.name", "Fixture")
    _git(
        root,
        "remote",
        "add",
        "origin",
        "https://github.com/HKUDS/Vibe-Trading.git",
    )
    _git(root, "add", ".")
    _git(root, "commit", "-m", "fixture")
    commit = _git(root, "rev-parse", "HEAD")
    notice = tmp_path / "notice.md"
    notice.write_text("fixture notice", encoding="utf-8")
    source = CandidateSource(
        source_id="vibe_trading",
        repository="https://github.com/HKUDS/Vibe-Trading",
        commit=commit,
        license="MIT",
        license_path="LICENSE",
        license_blob_sha=_git(root, "rev-parse", f"{commit}:LICENSE"),
        notice_path=notice.name,
        notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
        observed_at="2026-07-29",
    )
    return root, source


def test_discovery_uses_ast_and_verifies_commit_and_blobs(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)

    inventory = discover_vibe_trading(root, source=source)

    assert inventory["factor_count"] == 1
    assert inventory["upstream_code_executed"] is False
    assert len(inventory["inventory_hash"]) == 64
    row = inventory["factors"][0]
    assert row["upstream_id"] == "academic_demo"
    assert len(row["upstream_blob_sha"]) == 40
    assert row["columns_required"] == ["close"]

    draft = build_import_draft(
        inventory,
        upstream_ids=["academic_demo"],
    )
    candidate = CandidateFactor.from_mapping(draft["factors"][0])
    assert candidate.lifecycle_status == "imported"
    assert candidate.adapter is None
    assert candidate.allowed_in_strategy is False
    draft_catalog = ExternalFactorCatalog(
        path=tmp_path / "external_factors.yaml",
        sources={source.source_id: source},
        factors=(candidate,),
    )
    assert draft_catalog.computable_factor_refs == ()
    assert draft_catalog.build_zoo().factor_refs == ()
    try:
        draft_catalog.build_zoo([candidate.factor_ref])
    except ValueError as error:
        assert "尚无本地适配器" in str(error)
    else:
        raise AssertionError("imported draft must not enter Candidate Zoo")
    paths = write_discovery(
        tmp_path / "reports",
        inventory=inventory,
        draft=draft,
    )
    assert all(path.is_file() for path in paths)

    empty_catalog = {
        "schema_version": 4,
        "sources": draft["sources"],
        "factors": [],
    }
    bundle = build_import_bundle(
        catalog_payload=empty_catalog,
        inventory=inventory,
        draft=draft,
    )
    assert bundle.report["imported_count"] == 1
    assert bundle.report["target_lifecycle_status"] == "imported"
    assert bundle.report["adapter_bound_count"] == 0
    assert bundle.report["upstream_code_executed"] is False
    assert bundle.report["auto_modify_strategy"] is False
    assert empty_catalog["factors"] == []
    imported = CandidateFactor.from_mapping(
        bundle.catalog_payload["factors"][0]
    )
    assert imported.lifecycle_status == "imported"
    assert imported.adapter is None


def test_import_bundle_rejects_tampered_inventory_or_draft(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    inventory = discover_vibe_trading(root, source=source)
    draft = build_import_draft(
        inventory,
        upstream_ids=["academic_demo"],
    )
    catalog = {
        "schema_version": 4,
        "sources": draft["sources"],
        "factors": [],
    }
    tampered_inventory = dict(inventory)
    tampered_inventory["factor_count"] = 99
    try:
        build_import_bundle(
            catalog_payload=catalog,
            inventory=tampered_inventory,
            draft=draft,
        )
    except ValueError as error:
        assert "inventory_hash mismatch" in str(error)
    else:
        raise AssertionError("tampered inventory must fail closed")

    tampered_draft = {
        **draft,
        "factors": [
            {
                **draft["factors"][0],
                "description": "silently changed",
            }
        ],
    }
    try:
        build_import_bundle(
            catalog_payload=catalog,
            inventory=inventory,
            draft=tampered_draft,
        )
    except ValueError as error:
        assert "changed after discovery" in str(error)
    else:
        raise AssertionError("tampered import draft must fail closed")


def test_import_bundle_rejects_duplicate_or_changed_source(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    inventory = discover_vibe_trading(root, source=source)
    draft = build_import_draft(
        inventory,
        upstream_ids=["academic_demo"],
    )
    duplicate_catalog = {
        "schema_version": 4,
        "sources": draft["sources"],
        "factors": draft["factors"],
    }
    try:
        build_import_bundle(
            catalog_payload=duplicate_catalog,
            inventory=inventory,
            draft=draft,
        )
    except ValueError as error:
        assert "candidate import conflicts" in str(error)
    else:
        raise AssertionError("duplicate imported candidate must fail closed")

    changed_source = {
        "schema_version": 4,
        "sources": {
            "vibe_trading": {
                **draft["sources"]["vibe_trading"],
                "commit": "0" * 40,
            }
        },
        "factors": [],
    }
    try:
        build_import_bundle(
            catalog_payload=changed_source,
            inventory=inventory,
            draft=draft,
        )
    except ValueError as error:
        assert "source changed" in str(error)
    else:
        raise AssertionError("source drift must fail closed")


def test_discovery_rejects_checkout_at_wrong_commit(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    (root / "README.md").write_text("new commit", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "move head")

    try:
        discover_vibe_trading(root, source=source)
    except ValueError as error:
        assert "commit 不匹配" in str(error)
    else:
        raise AssertionError("wrong upstream commit must fail closed")


def test_discovery_rejects_dirty_checkout(tmp_path: Path) -> None:
    root, source = _upstream(tmp_path)
    factor = root / "agent" / "src" / "factors" / "zoo" / "academic" / "demo.py"
    factor.write_text("__alpha_meta__ = {}\n", encoding="utf-8")

    try:
        discover_vibe_trading(root, source=source)
    except ValueError as error:
        assert "必须干净" in str(error)
    else:
        raise AssertionError("dirty upstream checkout must fail closed")


def _review_manifest(root: Path, source: CandidateSource) -> dict:
    relative = "agent/src/factors/zoo/academic/demo.py"
    return {
        "schema_version": 1,
        "source_id": source.source_id,
        "source_commit": source.commit,
        "reviewed_by": "fixture_user",
        "reviewed_at": "2026-08-02T00:00:00+08:00",
        "rationale": "Formula and required columns reviewed from fixed file.",
        "factors": [
            {
                "upstream_id": "academic_demo",
                "upstream_path": relative,
                "upstream_blob_sha": _git(
                    root, "rev-parse", f"{source.commit}:{relative}"
                ),
                "nickname": "Reviewed demo",
                "themes": ["momentum"],
                "formula_latex": "close / ts_max(close, 20)",
                "columns_required": ["close"],
                "frequency": ["1d"],
                "min_warmup_bars": 20,
                "requires_sector": False,
                "notes": "Fixture review manifest.",
            }
        ],
    }


def test_review_manifest_discovers_fixed_blobs_without_code_execution(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    manifest = _review_manifest(root, source)

    inventory = discover_review_manifest(
        root,
        source=source,
        manifest=manifest,
    )
    draft = build_import_draft(
        inventory,
        upstream_ids=["academic_demo"],
    )

    assert inventory["discovery_mode"] == "review_manifest"
    assert inventory["upstream_code_executed"] is False
    assert inventory["factor_count"] == 1
    assert inventory["factors"][0]["upstream_blob_sha"] == (
        manifest["factors"][0]["upstream_blob_sha"]
    )
    assert draft["discovery_inventory_hash"] == inventory["inventory_hash"]


def test_review_manifest_uses_source_scoped_candidate_names(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    inventory = discover_review_manifest(
        root,
        source=source,
        manifest=_review_manifest(root, source),
    )
    inventory["source"]["source_id"] = "other_library"

    draft = build_import_draft(
        inventory,
        upstream_ids=["academic_demo"],
    )

    factor = draft["factors"][0]
    assert factor["factor_id"] == "external_other_library_academic_demo"
    assert factor["output_column"] == (
        "candidate_other_library_academic_demo"
    )


def test_discovery_cli_accepts_review_manifest(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root, source = _upstream(tmp_path)
    manifest_path = tmp_path / "factor_review_manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(
            _review_manifest(root, source),
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    catalog_path = tmp_path / "external_factors.yaml"
    source_metadata = source.metadata()
    source_metadata.pop("source_id")
    catalog_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 4,
                "sources": {source.source_id: source_metadata},
                "factors": [],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    output_dir = tmp_path / "discovery"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discover_external_factors.py",
            "--checkout",
            str(root),
            "--catalog",
            str(catalog_path),
            "--source-id",
            source.source_id,
            "--manifest",
            str(manifest_path),
            "--select",
            "academic_demo",
            "--output-dir",
            str(output_dir),
        ],
    )

    discover_pipeline.main()

    inventory_path = next(output_dir.glob("*.json"))
    draft_path = next(output_dir.glob("*.yaml"))
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    draft = yaml.safe_load(draft_path.read_text(encoding="utf-8"))
    assert inventory["discovery_mode"] == "review_manifest"
    assert inventory["upstream_code_executed"] is False
    assert draft["discovery_inventory_hash"] == inventory["inventory_hash"]


def test_review_manifest_rejects_blob_path_review_or_duplicate_drift(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    manifest = _review_manifest(root, source)
    wrong_blob = deepcopy(manifest)
    wrong_blob["factors"][0]["upstream_blob_sha"] = "0" * 40
    with pytest.raises(ValueError, match="file blob mismatch"):
        discover_review_manifest(root, source=source, manifest=wrong_blob)

    unsafe = deepcopy(manifest)
    unsafe["factors"][0]["upstream_path"] = "../outside.py"
    with pytest.raises(ValueError, match="id/formula/path is invalid"):
        discover_review_manifest(root, source=source, manifest=unsafe)

    no_timezone = deepcopy(manifest)
    no_timezone["reviewed_at"] = "2026-08-02T00:00:00"
    with pytest.raises(ValueError, match="include timezone"):
        discover_review_manifest(root, source=source, manifest=no_timezone)

    duplicate = deepcopy(manifest)
    duplicate["factors"].append(deepcopy(duplicate["factors"][0]))
    with pytest.raises(ValueError, match="duplicate upstream_id"):
        discover_review_manifest(root, source=source, manifest=duplicate)


def test_secondary_attribution_checkout_verifies_evidence_and_license_blobs(
    tmp_path: Path,
) -> None:
    root, source = _upstream(tmp_path)
    commit = source.commit
    evidence_path = "agent/src/factors/zoo/academic/demo.py"
    attribution = CandidateAttribution(
        name="fixture_reference",
        repository=source.repository,
        commit=commit,
        path=evidence_path,
        blob_sha=_git(root, "rev-parse", f"{commit}:{evidence_path}"),
        license="MIT",
        license_path="LICENSE",
        license_blob_sha=source.license_blob_sha,
    )

    report = verify_attribution_checkout(root, attribution=attribution)

    assert report["verified"] is True
    assert report["clean"] is True
    assert report["commit"] == commit
    assert report["evidence_blob_sha"] == attribution.blob_sha
    assert report["license_blob_sha"] == attribution.license_blob_sha

    bad = CandidateAttribution(
        **{
            **attribution.__dict__,
            "blob_sha": "0" * 40,
        }
    )
    try:
        verify_attribution_checkout(root, attribution=bad)
    except ValueError as error:
        assert "证据文件 blob" in str(error)
    else:
        raise AssertionError("wrong secondary evidence blob must fail closed")


def test_candidate_import_cli_applies_only_isolated_imported_candidate(
    tmp_path: Path, monkeypatch
) -> None:
    root, source = _upstream(tmp_path)
    inventory = discover_vibe_trading(root, source=source)
    draft = build_import_draft(
        inventory,
        upstream_ids=["academic_demo"],
    )
    discovery_paths = write_discovery(
        tmp_path / "discovery",
        inventory=inventory,
        draft=draft,
    )
    inventory_path = next(
        path for path in discovery_paths if path.suffix == ".json"
    )
    draft_path = next(
        path for path in discovery_paths if path.suffix == ".yaml"
    )
    catalog_path = tmp_path / "external_factors.yaml"
    catalog_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 4,
                "sources": draft["sources"],
                "factors": [],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    strategy_path = tmp_path / "strategy.yaml"
    strategy_before = b"formal strategy unchanged\n"
    strategy_path.write_bytes(strategy_before)
    plan_path = tmp_path / "import_plan.json"
    application_path = tmp_path / "import_application.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "apply_candidate_import.py",
            "--catalog",
            str(catalog_path),
            "--inventory",
            str(inventory_path),
            "--draft",
            str(draft_path),
            "--strategy",
            str(strategy_path),
            "--plan-output",
            str(plan_path),
            "--application-output",
            str(application_path),
            "--apply",
        ],
    )

    import_pipeline.main()

    catalog = load_external_factor_catalog(catalog_path)
    assert catalog.computable_factor_refs == ()
    assert len(catalog.factors) == 1
    factor = catalog.factors[0]
    assert factor.lifecycle_status == "imported"
    assert factor.adapter is None
    assert factor.allowed_in_strategy is False
    assert strategy_path.read_bytes() == strategy_before
    application = json.loads(application_path.read_text(encoding="utf-8"))
    assert application["applied"] is True
    assert application["adapter_bound_count"] == 0
    assert application["auto_promote"] is False
    assert application["auto_modify_strategy"] is False
