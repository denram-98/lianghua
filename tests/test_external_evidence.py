"""外部候选证据必须可验证、幂等且不可被不同内容覆盖。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quant.factors.external.evidence import (
    canonical_sha256,
    verify_evidence_report,
    write_immutable_evidence_json,
    write_once_evidence_json,
)


def _report(*, subject: str = "factor@1.0.0", elapsed: float = 1.0) -> dict:
    stable = {
        "schema_version": 1,
        "subject": subject,
        "passed": True,
        "auto_modify_strategy": False,
    }
    return {
        **stable,
        "evidence_hash": canonical_sha256(stable),
        "elapsed_seconds": elapsed,
    }


def test_immutable_evidence_reuses_same_hash_without_overwriting_runtime(
    tmp_path: Path,
) -> None:
    path = tmp_path / "evidence.json"
    first = _report(elapsed=1.0)
    repeated = _report(elapsed=2.0)

    written, created = write_immutable_evidence_json(
        path,
        first,
        runtime_fields=("elapsed_seconds",),
    )
    reused, created_again = write_immutable_evidence_json(
        path,
        repeated,
        runtime_fields=("elapsed_seconds",),
    )

    assert written == reused == path
    assert created is True
    assert created_again is False
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["elapsed_seconds"] == 1.0
    payload, evidence_hash = verify_evidence_report(
        persisted,
        runtime_fields=("elapsed_seconds",),
    )
    assert payload["subject"] == "factor@1.0.0"
    assert evidence_hash == first["evidence_hash"]


def test_immutable_evidence_rejects_different_or_tampered_content(
    tmp_path: Path,
) -> None:
    path = tmp_path / "evidence.json"
    write_immutable_evidence_json(
        path,
        _report(),
        runtime_fields=("elapsed_seconds",),
    )

    with pytest.raises(ValueError, match="evidence_hash 不同"):
        write_immutable_evidence_json(
            path,
            _report(subject="other@1.0.0"),
            runtime_fields=("elapsed_seconds",),
        )

    tampered = json.loads(path.read_text(encoding="utf-8"))
    tampered["passed"] = False
    path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="已有证据哈希无效"):
        write_immutable_evidence_json(
            path,
            _report(),
            runtime_fields=("elapsed_seconds",),
        )


def test_verify_evidence_rejects_runtime_field_used_as_stable_evidence() -> None:
    report = _report()

    with pytest.raises(ValueError, match="evidence_hash mismatch"):
        verify_evidence_report(report)


def test_write_once_evidence_refuses_even_identical_second_decision(
    tmp_path: Path,
) -> None:
    path = tmp_path / "decision.json"
    report = _report()
    report.pop("elapsed_seconds")

    assert write_once_evidence_json(path, report) == path
    original = path.read_bytes()

    with pytest.raises(ValueError, match="一次性证据目标已存在"):
        write_once_evidence_json(path, report)

    assert path.read_bytes() == original


def test_immutable_evidence_refuses_concurrent_writer_lock(
    tmp_path: Path,
) -> None:
    path = tmp_path / "evidence.json"
    lock = path.with_name(f".{path.name}.evidence.lock")
    lock.write_text("held", encoding="utf-8")

    with pytest.raises(ValueError, match="另一个进程写入"):
        write_immutable_evidence_json(
            path,
            _report(),
            runtime_fields=("elapsed_seconds",),
        )

    assert not path.exists()
    assert lock.read_text(encoding="utf-8") == "held"
