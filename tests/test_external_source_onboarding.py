"""外部来源准入必须固定 checkout、许可证、NOTICE 和人工审查。"""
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
    build_source_review_packet,
    build_source_onboarding_bundle,
    inspect_source_checkout,
    load_external_factor_catalog,
    verify_source_checkout,
)
from research.pipeline import onboard_candidate_source as source_pipeline
from research.pipeline import (
    prepare_candidate_source_review as source_review_pipeline,
)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def _fixture(tmp_path: Path) -> tuple[Path, Path, dict, dict, Path, Path]:
    checkout = tmp_path / "upstream"
    checkout.mkdir()
    (checkout / "LICENSE").write_text("Apache fixture\n", encoding="utf-8")
    (checkout / "README.md").write_text("factor library\n", encoding="utf-8")
    _git(checkout, "init")
    _git(checkout, "config", "user.email", "fixture@example.com")
    _git(checkout, "config", "user.name", "Fixture")
    _git(
        checkout,
        "remote",
        "add",
        "origin",
        "https://github.com/example/factor-library.git",
    )
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "fixture")
    commit = _git(checkout, "rev-parse", "HEAD")
    notice_input = tmp_path / "reviewed_notice.md"
    notice_input.write_text(
        "# Example factor library NOTICE\n\nReviewed Apache fixture source.\n",
        encoding="utf-8",
    )
    notice_sha = hashlib.sha256(notice_input.read_bytes()).hexdigest()
    source_payload = {
        "repository": "https://github.com/example/factor-library",
        "commit": commit,
        "license": "Apache-2.0",
        "license_path": "LICENSE",
        "license_blob_sha": _git(
            checkout, "rev-parse", f"{commit}:LICENSE"
        ),
        "notice_path": "notices/example_factor_library.md",
        "notice_sha256": notice_sha,
        "observed_at": "2026-08-02",
    }
    proposal = {
        "schema_version": 1,
        "source_id": "example_factor_library",
        "source": source_payload,
        "license_review": {
            "decision": "approve",
            "reviewed_by": "fixture_user",
            "reviewed_at": "2026-08-02T00:00:00+08:00",
            "rationale": "Fixture license and attribution reviewed.",
        },
        "auto_import_factors": False,
        "auto_promote": False,
        "auto_modify_strategy": False,
    }
    config = tmp_path / "config"
    config.mkdir()
    catalog_path = config / "external_factors.yaml"
    catalog_payload = {
        "schema_version": 4,
        "sources": {},
        "factors": [],
    }
    catalog_path.write_text(
        yaml.safe_dump(catalog_payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    strategy_path = config / "strategy.yaml"
    strategy_path.write_bytes(b"formal strategy unchanged\n")
    return (
        checkout,
        notice_input,
        proposal,
        catalog_payload,
        catalog_path,
        strategy_path,
    )


def test_source_onboarding_bundle_binds_review_checkout_and_notice(
    tmp_path: Path,
) -> None:
    checkout, notice, proposal, catalog, _, _ = _fixture(tmp_path)
    source = CandidateSource.from_mapping(
        proposal["source_id"], proposal["source"]
    )
    checkout_report = verify_source_checkout(checkout, source=source)

    bundle = build_source_onboarding_bundle(
        catalog_payload=catalog,
        proposal=proposal,
        checkout_report=checkout_report,
        notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
    )

    assert bundle.report["source_id"] == "example_factor_library"
    assert bundle.report["factor_count_before"] == 0
    assert bundle.report["factor_count_after"] == 0
    assert bundle.report["auto_import_factors"] is False
    assert bundle.report["auto_promote"] is False
    assert bundle.report["auto_modify_strategy"] is False
    assert catalog["sources"] == {}
    assert "example_factor_library" in bundle.catalog_payload["sources"]


def test_source_review_packet_is_fixed_but_never_authorized(
    tmp_path: Path,
) -> None:
    checkout, notice, proposal, catalog, _, _ = _fixture(tmp_path)
    inspected = inspect_source_checkout(
        checkout,
        license_path="LICENSE",
    )

    packet = build_source_review_packet(
        catalog_payload=catalog,
        source_id=proposal["source_id"],
        license_name="Apache-2.0",
        notice_path=proposal["source"]["notice_path"],
        notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
        observed_at="2026-08-02",
        checkout_report=inspected,
        strategy_sha256="a" * 64,
    )

    assert packet.source.commit == _git(checkout, "rev-parse", "HEAD")
    assert packet.proposal["license_review"]["decision"] == "pending"
    assert packet.proposal["license_review"]["reviewed_by"] is None
    assert packet.report["human_review_required"] is True
    assert packet.report["onboarding_authorized"] is False
    assert packet.report["auto_import_factors"] is False
    assert packet.report["auto_modify_strategy"] is False
    assert catalog["sources"] == {}

    bypass = deepcopy(packet.proposal)
    bypass["license_review"]["decision"] = "approve"
    with pytest.raises(
        ValueError,
        match="actor, rationale and timestamp",
    ):
        build_source_onboarding_bundle(
            catalog_payload=catalog,
            proposal=bypass,
            checkout_report=inspected,
            notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
        )


def test_source_review_cli_writes_only_unapproved_review_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checkout, notice, proposal, _, catalog_path, strategy_path = _fixture(
        tmp_path
    )
    proposal_output = tmp_path / "review.proposal.yaml"
    report_output = tmp_path / "review.json"
    catalog_before = catalog_path.read_bytes()
    strategy_before = strategy_path.read_bytes()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prepare_candidate_source_review.py",
            "--source-id",
            proposal["source_id"],
            "--checkout",
            str(checkout),
            "--license-name",
            "Apache-2.0",
            "--notice-file",
            str(notice),
            "--notice-path",
            proposal["source"]["notice_path"],
            "--observed-at",
            "2026-08-02",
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

    source_review_pipeline.main()

    generated = yaml.safe_load(
        proposal_output.read_text(encoding="utf-8")
    )
    report = json.loads(report_output.read_text(encoding="utf-8"))
    assert generated["license_review"]["decision"] == "pending"
    assert report["onboarding_authorized"] is False
    assert catalog_path.read_bytes() == catalog_before
    assert strategy_path.read_bytes() == strategy_before
    with pytest.raises(ValueError, match="拒绝覆盖"):
        source_review_pipeline.main()


def test_source_review_rejects_dirty_checkout(tmp_path: Path) -> None:
    checkout, _, _, _, _, _ = _fixture(tmp_path)
    (checkout / "README.md").write_text("dirty", encoding="utf-8")

    with pytest.raises(ValueError, match="必须干净"):
        inspect_source_checkout(checkout, license_path="LICENSE")


def test_source_onboarding_rejects_unapproved_review_or_notice_mismatch(
    tmp_path: Path,
) -> None:
    checkout, notice, proposal, catalog, _, _ = _fixture(tmp_path)
    source = CandidateSource.from_mapping(
        proposal["source_id"], proposal["source"]
    )
    checkout_report = verify_source_checkout(checkout, source=source)
    rejected = deepcopy(proposal)
    rejected["license_review"]["decision"] = "reject"

    with pytest.raises(ValueError, match="not approved"):
        build_source_onboarding_bundle(
            catalog_payload=catalog,
            proposal=rejected,
            checkout_report=checkout_report,
            notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
        )
    with pytest.raises(ValueError, match="NOTICE file does not match"):
        build_source_onboarding_bundle(
            catalog_payload=catalog,
            proposal=proposal,
            checkout_report=checkout_report,
            notice_sha256="0" * 64,
        )


def test_source_onboarding_rejects_duplicate_source_or_repository(
    tmp_path: Path,
) -> None:
    checkout, notice, proposal, catalog, _, _ = _fixture(tmp_path)
    source = CandidateSource.from_mapping(
        proposal["source_id"], proposal["source"]
    )
    checkout_report = verify_source_checkout(checkout, source=source)
    duplicate_id = deepcopy(catalog)
    duplicate_id["sources"][proposal["source_id"]] = proposal["source"]
    with pytest.raises(ValueError, match="source_id already registered"):
        build_source_onboarding_bundle(
            catalog_payload=duplicate_id,
            proposal=proposal,
            checkout_report=checkout_report,
            notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
        )

    duplicate_repo = deepcopy(catalog)
    duplicate_repo["sources"]["other_source"] = {
        **proposal["source"],
        "notice_path": "notices/other.md",
    }
    with pytest.raises(ValueError, match="repository already registered"):
        build_source_onboarding_bundle(
            catalog_payload=duplicate_repo,
            proposal=proposal,
            checkout_report=checkout_report,
            notice_sha256=hashlib.sha256(notice.read_bytes()).hexdigest(),
        )


def test_source_onboarding_cli_applies_source_and_notice_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, notice, proposal, _, catalog_path, strategy_path = _fixture(
        tmp_path
    )
    proposal_path = tmp_path / "source_proposal.yaml"
    proposal_path.write_text(
        yaml.safe_dump(proposal, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    strategy_before = strategy_path.read_bytes()
    plan_path = tmp_path / "source_plan.json"
    application_path = tmp_path / "source_application.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "onboard_candidate_source.py",
            "--proposal",
            str(proposal_path),
            "--checkout",
            str(checkout),
            "--notice-file",
            str(notice),
            "--catalog",
            str(catalog_path),
            "--strategy",
            str(strategy_path),
            "--plan-output",
            str(plan_path),
            "--application-output",
            str(application_path),
            "--apply",
        ],
    )

    source_pipeline.main()

    catalog = load_external_factor_catalog(catalog_path)
    assert tuple(catalog.sources) == ("example_factor_library",)
    assert catalog.factor_refs == ()
    assert catalog.computable_factor_refs == ()
    assert strategy_path.read_bytes() == strategy_before
    target_notice = catalog_path.parent / proposal["source"]["notice_path"]
    assert target_notice.read_bytes() == notice.read_bytes()
    application = json.loads(application_path.read_text(encoding="utf-8"))
    assert application["applied"] is True
    assert application["auto_import_factors"] is False

    target_notice.write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="NOTICE 内容"):
        load_external_factor_catalog(catalog_path)
