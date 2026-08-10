"""外部候选证据报告的统一哈希验证与不可变写入。"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

from quant.ops.run_safety import atomic_write_json


_SHA256 = re.compile(r"[0-9a-f]{64}")


@contextmanager
def _exclusive_evidence_write(target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_name(f".{target.name}.evidence.lock")
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ValueError(f"证据正在被另一个进程写入，拒绝并发覆盖: {target}") from exc
    os.close(descriptor)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def verify_evidence_report(
    value: Mapping[str, Any],
    *,
    runtime_fields: tuple[str, ...] = (),
) -> tuple[dict[str, Any], str]:
    """验证 evidence_hash；返回不含运行时字段和哈希字段的稳定载荷。"""
    payload = deepcopy(dict(value))
    for field in runtime_fields:
        payload.pop(field, None)
    evidence_hash = payload.pop("evidence_hash", None)
    if (
        not isinstance(evidence_hash, str)
        or not _SHA256.fullmatch(evidence_hash)
        or evidence_hash != canonical_sha256(payload)
    ):
        raise ValueError("evidence_hash mismatch")
    return payload, evidence_hash


def write_immutable_evidence_json(
    path: str | Path,
    report: Mapping[str, Any],
    *,
    runtime_fields: tuple[str, ...] = (),
) -> tuple[Path, bool]:
    """写新证据；同哈希幂等复用，不同内容拒绝覆盖。"""
    target = Path(path)
    _, evidence_hash = verify_evidence_report(
        report,
        runtime_fields=runtime_fields,
    )
    with _exclusive_evidence_write(target):
        if target.exists():
            existing = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(existing, Mapping):
                raise ValueError(f"已有证据不是 JSON object，拒绝覆盖: {target}")
            try:
                _, existing_hash = verify_evidence_report(
                    existing,
                    runtime_fields=runtime_fields,
                )
            except ValueError as exc:
                raise ValueError(f"已有证据哈希无效，拒绝覆盖: {target}") from exc
            if existing_hash == evidence_hash:
                return target, False
            raise ValueError(
                f"证据目标已存在且 evidence_hash 不同，拒绝覆盖: {target}"
            )
        atomic_write_json(target, dict(report))
        return target, True


def write_once_evidence_json(
    path: str | Path,
    report: Mapping[str, Any],
) -> Path:
    """只写一次人工决定等证据；即使内容相同也不允许覆盖或重记。"""
    target = Path(path)
    verify_evidence_report(report)
    with _exclusive_evidence_write(target):
        if target.exists():
            raise ValueError(f"一次性证据目标已存在，拒绝覆盖: {target}")
        atomic_write_json(target, dict(report))
    return target


__all__ = [
    "canonical_sha256",
    "verify_evidence_report",
    "write_immutable_evidence_json",
    "write_once_evidence_json",
]
