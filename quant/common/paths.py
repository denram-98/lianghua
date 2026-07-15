"""仓库路径解析。"""
from __future__ import annotations

from pathlib import Path

from .config import get_repo_root


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_prices_dir() -> Path:
    from .config import load_data_config

    cfg = load_data_config()
    out = cfg.get("output", {})
    return get_repo_root() / out.get("dir", "data/prices")
