"""因子级预审只能固定证据，不能冒充人工批准的发现清单。"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from quant.factors.external import (
    CandidateSource,
    build_factor_review_packet,
    discover_review_manifest,
    finalize_factor_review_manifest,
)
from research.pipeline import (
    finalize_candidate_factor_review as factor_review_finalize_pipeline,
    prepare_candidate_factor_review as factor_review_pipeline,
)


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout.strip()


def _fixture(tmp_path: Path) -> tuple[
    Path,
    dict,
    dict,
    Path,
    Path,
    Path,
    Path,
]:
    checkout = tmp_path / "upstream"
    checkout.mkdir()
    (checkout / "LICENSE").write_text("MIT fixture\n", encoding="utf-8")
    formula_path = checkout / "factors.py"
    formula_path.write_text("FORMULA = 'close / open'\n", encoding="utf-8")
    _git(checkout, "init")
    _git(checkout, "config", "user.email", "fixture@example.com")
    _git(checkout, "config", "user.name", "Fixture")
    _git(
        checkout,
        "remote",
        "add",
        "origin",
        "https://github.com/example/formula-library.git",
    )
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "fixture")
    commit = _git(checkout, "rev-parse", "HEAD")
    notice_sha = hashlib.sha256(b"reviewed notice\n").hexdigest()
    source_proposal = {
        "schema_version": 1,
        "source_id": "example_formula_library",
        "source": {
            "repository": "https://github.com/example/formula-library",
            "commit": commit,
            "license": "MIT",
            "license_path": "LICENSE",
            "license_blob_sha": _git(
                checkout,
                "rev-parse",
                f"{commit}:LICENSE",
            ),
            "notice_path": "notices/example_formula_library.md",
            "notice_sha256": notice_sha,
            "observed_at": "2026-08-06",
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
    specification = {
        "schema_version": 1,
        "source_id": source_proposal["source_id"],
        "source_commit": commit,
        "candidates": [
            {
                "upstream_id": "demo_ratio",
                "upstream_path": "factors.py",
                "nickname": "Demo ratio",
                "themes": ["price_shape"],
                "formula_latex": "(close-open)/(high-low+1e-12)",
                "columns_required": ["open", "high", "low", "close"],
                "frequency": ["1d"],
                "min_warmup_bars": 1,
                "requires_sector": False,
                "notes": "Pending fixture review.",
            }
        ],
    }
    source_path = tmp_path / "source.proposal.yaml"
    source_path.write_text(
        yaml.safe_dump(
            source_proposal,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    spec_path = tmp_path / "factor_spec.yaml"
    spec_path.write_text(
        yaml.safe_dump(
            specification,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    catalog_path = tmp_path / "external_factors.yaml"
    catalog_path.write_text(
        yaml.safe_dump(
            {"schema_version": 4, "sources": {}, "factors": []},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    strategy_path = tmp_path / "strategy.yaml"
    strategy_path.write_bytes(b"formal strategy unchanged\n")
    return (
        checkout,
        source_proposal,
        specification,
        source_path,
        spec_path,
        catalog_path,
        strategy_path,
    )


def test_factor_review_packet_binds_blob_but_authorizes_nothing(
    tmp_path: Path,
) -> None:
    checkout, source_proposal, specification, *_ = _fixture(tmp_path)
    packet = build_factor_review_packet(
        checkout,
        source_proposal=source_proposal,
        specification=specification,
        catalog_sha256="a" * 64,
        strategy_sha256="b" * 64,
        source_registry_state="unregistered",
    )

    assert packet.proposal["review"]["decision"] == "pending"
    assert packet.proposal["review"]["reviewed_by"] is None
    assert packet.proposal["auto_discover"] is False
    assert packet.proposal["auto_import"] is False
    assert packet.proposal["auto_compute"] is False
    assert packet.proposal["auto_promote"] is False
    assert packet.proposal["auto_modify_strategy"] is False
    candidate = packet.proposal["candidate_entries"][0]
    assert candidate["upstream_id"] == "demo_ratio"
    assert candidate["upstream_blob_sha"] == _git(
        checkout,
        "rev-parse",
        f"{source_proposal['source']['commit']}:factors.py",
    )
    assert packet.report["discovery_authorized"] is False
    assert packet.report["upstream_code_executed"] is False

    source = CandidateSource.from_mapping(
        source_proposal["source_id"],
        source_proposal["source"],
    )
    with pytest.raises(ValueError, match="actor, rationale and timestamp"):
        discover_review_manifest(
            checkout,
            source=source,
            manifest=packet.proposal,
        )


def test_factor_review_rejects_dirty_unsafe_duplicate_or_rejected_source(
    tmp_path: Path,
) -> None:
    checkout, source_proposal, specification, *_ = _fixture(tmp_path)
    unsafe = deepcopy(specification)
    unsafe["candidates"][0]["upstream_path"] = "../outside.py"
    with pytest.raises(ValueError, match="id/formula/path is invalid"):
        build_factor_review_packet(
            checkout,
            source_proposal=source_proposal,
            specification=unsafe,
            catalog_sha256="a" * 64,
            strategy_sha256="b" * 64,
            source_registry_state="unregistered",
        )

    duplicate = deepcopy(specification)
    duplicate["candidates"].append(deepcopy(duplicate["candidates"][0]))
    with pytest.raises(ValueError, match="duplicate upstream_id"):
        build_factor_review_packet(
            checkout,
            source_proposal=source_proposal,
            specification=duplicate,
            catalog_sha256="a" * 64,
            strategy_sha256="b" * 64,
            source_registry_state="unregistered",
        )

    rejected = deepcopy(source_proposal)
    rejected["license_review"]["decision"] = "reject"
    with pytest.raises(ValueError, match="rejected source"):
        build_factor_review_packet(
            checkout,
            source_proposal=rejected,
            specification=specification,
            catalog_sha256="a" * 64,
            strategy_sha256="b" * 64,
            source_registry_state="unregistered",
        )

    (checkout / "factors.py").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(ValueError, match="必须干净"):
        build_factor_review_packet(
            checkout,
            source_proposal=source_proposal,
            specification=specification,
            catalog_sha256="a" * 64,
            strategy_sha256="b" * 64,
            source_registry_state="unregistered",
        )


def test_factor_review_cli_writes_only_pending_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (
        checkout,
        _,
        _,
        source_path,
        spec_path,
        catalog_path,
        strategy_path,
    ) = _fixture(tmp_path)
    proposal_output = tmp_path / "factor_review.proposal.yaml"
    report_output = tmp_path / "factor_review.review.json"
    catalog_before = catalog_path.read_bytes()
    strategy_before = strategy_path.read_bytes()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prepare_candidate_factor_review.py",
            "--source-proposal",
            str(source_path),
            "--checkout",
            str(checkout),
            "--specification",
            str(spec_path),
            "--catalog",
            str(catalog_path),
            "--strategy",
            str(strategy_path),
            "--proposal-output",
            str(proposal_output),
            "--report-output",
            str(report_output),
        ],
    )

    factor_review_pipeline.main()

    proposal = yaml.safe_load(proposal_output.read_text(encoding="utf-8"))
    report = json.loads(report_output.read_text(encoding="utf-8"))
    assert proposal["review"]["decision"] == "pending"
    assert report["discovery_authorized"] is False
    assert report["source_registry_state"] == "unregistered"
    assert catalog_path.read_bytes() == catalog_before
    assert strategy_path.read_bytes() == strategy_before
    with pytest.raises(ValueError, match="拒绝覆盖"):
        factor_review_pipeline.main()


def _approved_review(packet) -> dict:
    reviewed = deepcopy(packet.proposal)
    reviewed["review"] = {
        "decision": "approve",
        "reviewed_by": "fixture_reviewer",
        "reviewed_at": "2026-08-06T12:00:00+08:00",
        "rationale": "Fixed formula, columns and warmup reviewed.",
    }
    return reviewed


def test_factor_review_finalization_produces_discovery_manifest_only(
    tmp_path: Path,
) -> None:
    checkout, source_proposal, specification, *_ = _fixture(tmp_path)
    source = CandidateSource.from_mapping(
        source_proposal["source_id"],
        source_proposal["source"],
    )
    packet = build_factor_review_packet(
        checkout,
        source_proposal=source_proposal,
        specification=specification,
        catalog_sha256="a" * 64,
        strategy_sha256="b" * 64,
        source_registry_state="unregistered",
    )

    finalization = finalize_factor_review_manifest(
        checkout,
        source=source,
        prepared_proposal=packet.proposal,
        preparation_report=packet.report,
        reviewed_proposal=_approved_review(packet),
        catalog_sha256="c" * 64,
        strategy_sha256="d" * 64,
        source_registered=True,
    )
    inventory = discover_review_manifest(
        checkout,
        source=source,
        manifest=finalization.manifest,
    )

    assert finalization.manifest["reviewed_by"] == "fixture_reviewer"
    assert finalization.manifest["factors"] == (
        packet.proposal["candidate_entries"]
    )
    assert finalization.report["manifest_authorized"] is True
    assert finalization.report["discovery_executed"] is False
    assert finalization.report["auto_import"] is False
    assert finalization.report["auto_modify_strategy"] is False
    assert inventory["inventory_hash"] == (
        finalization.report["discovery_inventory_preview_hash"]
    )


def test_factor_review_finalization_rejects_missing_approval_or_drift(
    tmp_path: Path,
) -> None:
    checkout, source_proposal, specification, *_ = _fixture(tmp_path)
    source = CandidateSource.from_mapping(
        source_proposal["source_id"],
        source_proposal["source"],
    )
    packet = build_factor_review_packet(
        checkout,
        source_proposal=source_proposal,
        specification=specification,
        catalog_sha256="a" * 64,
        strategy_sha256="b" * 64,
        source_registry_state="unregistered",
    )
    reviewed = _approved_review(packet)

    with pytest.raises(ValueError, match="must be registered"):
        finalize_factor_review_manifest(
            checkout,
            source=source,
            prepared_proposal=packet.proposal,
            preparation_report=packet.report,
            reviewed_proposal=reviewed,
            catalog_sha256="c" * 64,
            strategy_sha256="d" * 64,
            source_registered=False,
        )

    pending = deepcopy(reviewed)
    pending["review"]["decision"] = "pending"
    with pytest.raises(ValueError, match="not approved"):
        finalize_factor_review_manifest(
            checkout,
            source=source,
            prepared_proposal=packet.proposal,
            preparation_report=packet.report,
            reviewed_proposal=pending,
            catalog_sha256="c" * 64,
            strategy_sha256="d" * 64,
            source_registered=True,
        )

    changed_formula = deepcopy(reviewed)
    changed_formula["candidate_entries"][0]["formula_latex"] = "tampered"
    with pytest.raises(ValueError, match="outside review fields"):
        finalize_factor_review_manifest(
            checkout,
            source=source,
            prepared_proposal=packet.proposal,
            preparation_report=packet.report,
            reviewed_proposal=changed_formula,
            catalog_sha256="c" * 64,
            strategy_sha256="d" * 64,
            source_registered=True,
        )

    bad_report = deepcopy(packet.report)
    bad_report["candidate_count"] = 99
    with pytest.raises(ValueError, match="evidence hash mismatch"):
        finalize_factor_review_manifest(
            checkout,
            source=source,
            prepared_proposal=packet.proposal,
            preparation_report=bad_report,
            reviewed_proposal=reviewed,
            catalog_sha256="c" * 64,
            strategy_sha256="d" * 64,
            source_registered=True,
        )

    (checkout / "factors.py").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(ValueError, match="必须干净"):
        finalize_factor_review_manifest(
            checkout,
            source=source,
            prepared_proposal=packet.proposal,
            preparation_report=packet.report,
            reviewed_proposal=reviewed,
            catalog_sha256="c" * 64,
            strategy_sha256="d" * 64,
            source_registered=True,
        )


def test_factor_review_finalization_cli_preserves_catalog_and_strategy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (
        checkout,
        source_proposal,
        specification,
        _,
        _,
        catalog_path,
        strategy_path,
    ) = _fixture(tmp_path)
    source = CandidateSource.from_mapping(
        source_proposal["source_id"],
        source_proposal["source"],
    )
    packet = build_factor_review_packet(
        checkout,
        source_proposal=source_proposal,
        specification=specification,
        catalog_sha256="a" * 64,
        strategy_sha256="b" * 64,
        source_registry_state="unregistered",
    )
    notices = catalog_path.parent / "notices"
    notices.mkdir()
    (notices / "example_formula_library.md").write_bytes(
        b"reviewed notice\n"
    )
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
    prepared_path = tmp_path / "prepared.yaml"
    prepared_path.write_text(
        yaml.safe_dump(
            packet.proposal,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    preparation_report_path = tmp_path / "preparation.json"
    preparation_report_path.write_text(
        json.dumps(packet.report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    reviewed_path = tmp_path / "reviewed.yaml"
    reviewed_path.write_text(
        yaml.safe_dump(
            _approved_review(packet),
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    manifest_path = tmp_path / "manifest.yaml"
    finalization_path = tmp_path / "finalization.json"
    catalog_before = catalog_path.read_bytes()
    strategy_before = strategy_path.read_bytes()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "finalize_candidate_factor_review.py",
            "--prepared-proposal",
            str(prepared_path),
            "--preparation-report",
            str(preparation_report_path),
            "--reviewed-proposal",
            str(reviewed_path),
            "--checkout",
            str(checkout),
            "--catalog",
            str(catalog_path),
            "--strategy",
            str(strategy_path),
            "--manifest-output",
            str(manifest_path),
            "--report-output",
            str(finalization_path),
        ],
    )

    factor_review_finalize_pipeline.main()

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(finalization_path.read_text(encoding="utf-8"))
    inventory = discover_review_manifest(
        checkout,
        source=source,
        manifest=manifest,
    )
    assert report["manifest_authorized"] is True
    assert report["discovery_executed"] is False
    assert inventory["factor_count"] == 1
    assert catalog_path.read_bytes() == catalog_before
    assert strategy_path.read_bytes() == strategy_before
    with pytest.raises(ValueError, match="拒绝覆盖"):
        factor_review_finalize_pipeline.main()
