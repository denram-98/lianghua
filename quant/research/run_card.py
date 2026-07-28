"""研究 Run Card：记录一次实验的可复现身份、输入与产物。"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Any, Iterable, Self

import numpy as np
import pandas as pd


RUN_CARD_SCHEMA_VERSION = 1
_SECRET_FRAGMENTS = ("token", "password", "secret", "api_key", "webhook")


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"无法序列化 {type(value).__name__}")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    ).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temp = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                payload,
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                default=_json_default,
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _redact(value: Any, *, key: str = "") -> Any:
    if any(fragment in key.lower() for fragment in _SECRET_FRAGMENTS):
        return "<redacted>"
    if isinstance(value, dict):
        return {
            str(child_key): _redact(child, key=str(child_key))
            for child_key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(child) for child in value]
    return value


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _run_git(repo_root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    return completed.stdout.strip()


def _bounded_file_fingerprints(
    repo_root: Path,
    relatives: Iterable[str],
) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for relative in sorted(set(relatives)):
        path = repo_root / relative
        entry: dict[str, Any] = {"path": Path(relative).as_posix()}
        if not path.is_file():
            entry["exists"] = False
            files.append(entry)
            continue
        size = path.stat().st_size
        entry.update({"exists": True, "size_bytes": size})
        if size <= 10 * 1024 * 1024:
            entry["sha256"] = _sha256_file(path)
        else:
            entry["sha256"] = None
            entry["hash_skipped_reason"] = "file_larger_than_10mb"
        files.append(entry)
    return files


def _git_snapshot(repo_root: Path) -> dict[str, Any]:
    try:
        commit = _run_git(repo_root, "rev-parse", "HEAD")
        branch = _run_git(repo_root, "branch", "--show-current")
        status = _run_git(repo_root, "status", "--porcelain=v1", "--untracked-files=all")
        tracked_names = _run_git(
            repo_root, "diff", "--name-only", "HEAD", "--", "."
        ).splitlines()
        tracked_files = _bounded_file_fingerprints(repo_root, tracked_names)
        untracked_names = _run_git(
            repo_root, "ls-files", "--others", "--exclude-standard"
        ).splitlines()
        untracked_files = _bounded_file_fingerprints(repo_root, untracked_names)
        return {
            "available": True,
            "commit": commit,
            "branch": branch or None,
            "dirty": bool(status),
            "status_sha256": _sha256_bytes(status.encode("utf-8")),
            "tracked_files": tracked_files,
            "tracked_diff_sha256": _sha256_bytes(
                _canonical_json(tracked_files)
            ),
            "untracked_files": untracked_files,
            "untracked_sha256": _sha256_bytes(
                _canonical_json(untracked_files)
            ),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _environment_snapshot(*, include_packages: bool) -> dict[str, Any]:
    environment: dict[str, Any] = {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
    }
    if include_packages:
        packages: dict[str, str] = {}
        for distribution in importlib.metadata.distributions():
            name = distribution.metadata.get("Name")
            if name:
                packages[str(name).lower()] = distribution.version
        environment["packages"] = dict(sorted(packages.items()))
    return environment


def _config_snapshot(
    config: dict[str, Any],
    *,
    config_paths: Iterable[Path],
    repo_root: Path,
) -> dict[str, Any]:
    redacted = _redact(config)
    files: list[dict[str, Any]] = []
    for path in sorted({Path(item) for item in config_paths}, key=str):
        entry: dict[str, Any] = {"path": _relative_path(path, repo_root)}
        if path.is_file():
            entry.update(
                {
                    "exists": True,
                    "size_bytes": path.stat().st_size,
                    "sha256": _sha256_file(path),
                }
            )
        else:
            entry["exists"] = False
        files.append(entry)
    return {
        "resolved": redacted,
        "resolved_sha256": _sha256_bytes(_canonical_json(redacted)),
        "files": files,
    }


def _dataframe_snapshot(frame: pd.DataFrame) -> dict[str, Any]:
    schema = {
        "columns": [str(column) for column in frame.columns],
        "dtypes": [str(dtype) for dtype in frame.dtypes],
    }
    digest = hashlib.sha256(_canonical_json(schema))
    if len(frame):
        row_hashes = pd.util.hash_pandas_object(
            frame, index=False, categorize=True
        ).to_numpy(dtype="uint64", copy=False)
        digest.update(row_hashes.tobytes())
    snapshot: dict[str, Any] = {
        **schema,
        "rows": int(len(frame)),
        "sha256": digest.hexdigest(),
    }
    if "date" in frame.columns and len(frame):
        dates = pd.to_datetime(frame["date"], errors="coerce").dropna()
        if not dates.empty:
            snapshot["date_min"] = dates.min().isoformat()
            snapshot["date_max"] = dates.max().isoformat()
    if "code" in frame.columns:
        snapshot["code_count"] = int(frame["code"].nunique(dropna=True))
    return snapshot


class ResearchRunCard:
    """一次正式研究运行的可信记录。

    Interface:
    - 进入上下文前设置 Python/NumPy 随机种子并写入 ``running`` 卡片；
    - ``record_dataframe`` 记录实际进入研究的数据指纹；
    - ``record_artifacts`` 登记本次运行明确产生的文件。

    退出上下文时自动写入成功或失败状态和所有已登记产物的 SHA-256。
    """

    def __init__(
        self,
        *,
        run_type: str,
        output_dir: str | Path,
        repo_root: str | Path,
        config: dict[str, Any],
        config_paths: Iterable[str | Path] = (),
        random_seed: int,
        include_packages: bool = True,
    ) -> None:
        if not str(run_type).strip():
            raise ValueError("run_type 不能为空")
        self.run_type = str(run_type)
        self.output_dir = Path(output_dir)
        self.repo_root = Path(repo_root)
        self.random_seed = int(random_seed)
        self.include_packages = bool(include_packages)
        self.run_id = (
            f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-"
            f"{self.run_type}-{uuid.uuid4().hex[:12]}"
        )
        self.started_at = _utc_now()
        self._data: dict[str, dict[str, Any]] = {}
        self._artifact_paths: set[Path] = set()
        self._git: dict[str, Any] | None = None
        self._environment: dict[str, Any] | None = None
        self._final_artifacts: list[dict[str, Any]] | None = None
        self._config = _config_snapshot(
            config,
            config_paths=(Path(path) for path in config_paths),
            repo_root=self.repo_root,
        )
        self.card_dir = self.output_dir / "run_cards" / self.run_id
        self.card_path = self.card_dir / "run_card.json"
        self.latest_path = self.output_dir / "latest_run_card.json"

    def __enter__(self) -> Self:
        random.seed(self.random_seed)
        np.random.seed(self.random_seed)
        self._git = _git_snapshot(self.repo_root)
        self._environment = _environment_snapshot(
            include_packages=self.include_packages
        )
        self._write(status="running")
        return self

    def record_dataframe(self, name: str, frame: pd.DataFrame) -> None:
        if not str(name).strip():
            raise ValueError("data name 不能为空")
        self._data[str(name)] = _dataframe_snapshot(frame)
        self._write(status="running")

    def record_artifacts(self, *paths: str | Path) -> None:
        self._artifact_paths.update(Path(path) for path in paths)

    def _snapshot_artifacts(self) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        snapshot_dir = self.card_dir / "artifacts"
        for index, path in enumerate(sorted(self._artifact_paths, key=str), 1):
            entry: dict[str, Any] = {
                "source_path": _relative_path(path, self.repo_root)
            }
            if path.is_file():
                snapshot = snapshot_dir / f"{index:03d}-{path.name}"
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                temp = snapshot.with_suffix(f"{snapshot.suffix}.tmp")
                shutil.copy2(path, temp)
                os.replace(temp, snapshot)
                entry.update(
                    {
                        "exists": True,
                        "snapshot_path": _relative_path(snapshot, self.repo_root),
                        "size_bytes": snapshot.stat().st_size,
                        "sha256": _sha256_file(snapshot),
                    }
                )
            else:
                entry["exists"] = False
            artifacts.append(entry)
        return artifacts

    def _payload(
        self,
        *,
        status: str,
        error: BaseException | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": RUN_CARD_SCHEMA_VERSION,
            "run_id": self.run_id,
            "run_type": self.run_type,
            "status": status,
            "started_at": self.started_at,
            "finished_at": _utc_now() if status != "running" else None,
            "command": [str(value) for value in sys.argv],
            "working_directory": str(Path.cwd()),
            "random_seed": self.random_seed,
            "git": self._git or {"available": False, "error": "not_started"},
            "environment": self._environment or {},
            "config": self._config,
            "data": self._data,
            "artifacts": self._final_artifacts or [],
        }
        if error is not None:
            payload["error"] = {
                "type": type(error).__name__,
                "message": str(error),
            }
        return payload

    def _write(
        self,
        *,
        status: str,
        error: BaseException | None = None,
    ) -> None:
        payload = self._payload(status=status, error=error)
        _atomic_write_json(self.card_path, payload)
        _atomic_write_json(self.latest_path, payload)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        self._final_artifacts = self._snapshot_artifacts()
        self._write(
            status="failed" if exc is not None else "succeeded",
            error=exc,
        )
        return False
