"""显式应用 imported→computable 激活事务；默认只生成计划。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml

try:
    from ._common import REPO_ROOT, RESEARCH_ROOT
except ImportError:
    from _common import REPO_ROOT, RESEARCH_ROOT

from quant.factors.external import (
    build_computable_activation_bundle,
    load_external_factor_catalog,
)
from quant.ops.run_safety import atomic_write_json
from quant.research import load_hypothesis_registry


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="校验人工批准并显式应用候选 computable 激活事务"
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--active-hypotheses",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_hypotheses.yaml",
    )
    parser.add_argument("--pending-hypotheses", type=Path, required=True)
    parser.add_argument("--readiness", type=Path, required=True)
    parser.add_argument("--decision", type=Path, required=True)
    parser.add_argument(
        "--strategy",
        type=Path,
        default=REPO_ROOT / "config" / "strategy.yaml",
    )
    parser.add_argument(
        "--plan-output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "activation"
            / "activation_apply_plan.json"
        ),
    )
    parser.add_argument(
        "--application-output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "candidates"
            / "activation"
            / "activation_application.json"
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="显式写入；省略时只生成计划",
    )
    return parser.parse_args()


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"YAML 必须是映射: {path}")
    return dict(payload)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stage_bytes(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".activation.tmp", dir=path.parent
    )
    staged = Path(raw)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    return staged


def _yaml_bytes(payload: Mapping[str, Any]) -> bytes:
    return yaml.safe_dump(
        dict(payload),
        allow_unicode=True,
        sort_keys=False,
    ).encode("utf-8")


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(payload), ensure_ascii=False, indent=2, allow_nan=False
    ).encode("utf-8")


def _payload_sha256(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _restore(path: Path, original: bytes | None) -> None:
    if original is None:
        path.unlink(missing_ok=True)
        return
    staged = _stage_bytes(path, original)
    try:
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _commit_staged(
    *,
    staged: Mapping[Path, Path],
    remove: tuple[Path, ...] = (),
    post_commit: Callable[[], None] | None = None,
) -> None:
    """尽力提供多文件事务：异常时按原字节恢复所有目标。"""
    targets = tuple(staged) + tuple(remove)
    originals = {
        path: path.read_bytes() if path.exists() else None for path in targets
    }
    try:
        for target, temporary in staged.items():
            os.replace(temporary, target)
        for target in remove:
            target.unlink(missing_ok=True)
        if post_commit is not None:
            post_commit()
    except Exception:
        restore_errors: list[str] = []
        for target, original in originals.items():
            try:
                _restore(target, original)
            except Exception as exc:  # pragma: no cover - 极端磁盘故障
                restore_errors.append(f"{target}: {exc}")
        if restore_errors:
            raise RuntimeError(
                "activation transaction failed and rollback was incomplete: "
                + "; ".join(restore_errors)
            )
        raise
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)


def main() -> None:
    args = _arguments()
    catalog_file_hash = _file_sha256(args.catalog)
    active_file_hash = _file_sha256(args.active_hypotheses)
    pending_file_hash = _file_sha256(args.pending_hypotheses)
    catalog_payload = _load_yaml(args.catalog)
    active_payload = _load_yaml(args.active_hypotheses)
    pending_payload = _load_yaml(args.pending_hypotheses)
    readiness = json.loads(args.readiness.read_text(encoding="utf-8"))
    decision = json.loads(args.decision.read_text(encoding="utf-8"))
    bundle = build_computable_activation_bundle(
        catalog_payload=catalog_payload,
        active_hypotheses_payload=active_payload,
        pending_hypotheses_payload=pending_payload,
        readiness_report=readiness,
        decision_record=decision,
    )
    atomic_write_json(args.plan_output, bundle.report)
    print(
        f"激活计划通过：{bundle.report['activated_factor_ref']}，"
        f"evidence_hash={bundle.report['evidence_hash']}"
    )
    print(f"      {args.plan_output}")
    if not args.apply:
        print("只生成计划；未写目录。确认后需显式追加 --apply。")
        return

    strategy_before = _file_sha256(args.strategy)
    application = dict(bundle.report)
    application["plan_evidence_hash"] = application.pop("evidence_hash")
    application.update({
        "applied": True,
        "applied_at": datetime.now(timezone.utc).isoformat(),
        "strategy_sha256_before": strategy_before,
        "strategy_sha256_after": strategy_before,
    })
    application["evidence_hash"] = _payload_sha256(application)
    staged: dict[Path, Path] = {
        args.catalog: _stage_bytes(
            args.catalog, _yaml_bytes(bundle.catalog_payload)
        ),
        args.active_hypotheses: _stage_bytes(
            args.active_hypotheses,
            _yaml_bytes(bundle.active_hypotheses_payload),
        ),
        args.application_output: _stage_bytes(
            args.application_output, _json_bytes(application)
        ),
    }
    remove: tuple[Path, ...] = ()
    if bundle.pending_hypotheses_payload is None:
        remove = (args.pending_hypotheses,)
    else:
        staged[args.pending_hypotheses] = _stage_bytes(
            args.pending_hypotheses,
            _yaml_bytes(bundle.pending_hypotheses_payload),
        )

    try:
        # 在临时文件上执行真实加载器校验，再检查原文件没有并发漂移。
        staged_catalog = load_external_factor_catalog(staged[args.catalog])
        staged_registry = load_hypothesis_registry(
            staged[args.active_hypotheses]
        )
        staged_zoo = staged_catalog.build_zoo()
        staged_registry.validate_factor_instances(staged_zoo)
        staged_registry.require_coverage(
            {
                ref: staged_zoo.parameter_hash(ref)
                for ref in staged_catalog.computable_factor_refs
            }
        )
        if bundle.pending_hypotheses_payload is not None:
            load_hypothesis_registry(staged[args.pending_hypotheses])
        if _file_sha256(args.strategy) != strategy_before:
            raise RuntimeError("strategy.yaml changed while activation was staged")
        if _file_sha256(args.catalog) != catalog_file_hash:
            raise RuntimeError("catalog changed while activation was staged")
        if _file_sha256(args.active_hypotheses) != active_file_hash:
            raise RuntimeError(
                "active hypotheses changed while activation was staged"
            )
        if _file_sha256(args.pending_hypotheses) != pending_file_hash:
            raise RuntimeError(
                "pending hypotheses changed while activation was staged"
            )

        _commit_staged(staged=staged, remove=remove)
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
    if _file_sha256(args.strategy) != strategy_before:
        raise RuntimeError("strategy.yaml changed during activation")
    print("显式激活事务已应用；正式策略 SHA-256 保持不变。")
    print(f"      {args.application_output}")
if __name__ == "__main__":
    main()
