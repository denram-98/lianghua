"""统一配置加载：根 config/、final work/config/（日常运维）、research/config/（回测研究）。"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT: Path | None = None

PROFILE_OPS = "ops"
PROFILE_RESEARCH = "research"


def get_repo_root() -> Path:
    global _REPO_ROOT
    if _REPO_ROOT is None:
        _REPO_ROOT = Path(__file__).resolve().parents[2]
    return _REPO_ROOT


def get_profile_root(profile: str = PROFILE_OPS) -> Path:
    if profile == PROFILE_RESEARCH:
        return get_repo_root() / "research"
    return get_repo_root() / "final work"


def get_fw_root() -> Path:
    """日常运维根目录（final work）。"""
    return get_profile_root(PROFILE_OPS)


def get_research_root() -> Path:
    return get_profile_root(PROFILE_RESEARCH)


def get_config_dir() -> Path:
    return get_repo_root() / "config"


def get_profile_config_dir(profile: str = PROFILE_OPS) -> Path:
    return get_profile_root(profile) / "config"


def get_fw_config_dir() -> Path:
    return get_profile_config_dir(PROFILE_OPS)


def get_research_config_dir() -> Path:
    return get_profile_config_dir(PROFILE_RESEARCH)


def resolve_repo_path(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute():
        return p
    return get_repo_root() / p


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_profile_yaml(name: str, profile: str = PROFILE_OPS) -> dict[str, Any]:
    return load_yaml(get_profile_config_dir(profile) / name)


@lru_cache(maxsize=1)
def load_data_config() -> dict[str, Any]:
    return load_yaml(get_config_dir() / "data.yaml")


@lru_cache(maxsize=1)
def load_strategy_config() -> dict[str, Any]:
    """读取研究与日常运维共用的唯一 Strategy Specification。"""
    strategy = load_yaml(get_config_dir() / "strategy.yaml")
    if not strategy:
        raise ValueError("缺少共享策略配置: config/strategy.yaml")
    return strategy


@lru_cache(maxsize=2)
def load_experiment(profile: str = PROFILE_OPS) -> dict[str, Any]:
    experiment = load_profile_yaml("experiment.yaml", profile)
    # profile 只定义数据 Adapter 与 Rebalance Policy；策略规格始终来自根配置。
    experiment["strategy"] = dict(load_strategy_config())
    return experiment


def load_fw_yaml(name: str) -> dict[str, Any]:
    """读取日常运维配置（final work/config）。"""
    return load_profile_yaml(name, PROFILE_OPS)


def load_research_yaml(name: str) -> dict[str, Any]:
    return load_profile_yaml(name, PROFILE_RESEARCH)


@lru_cache(maxsize=1)
def load_ops_config() -> dict[str, Any]:
    """兼容 quant.ops.config.load_ops_config。"""
    return load_fw_yaml("ops.yaml")


def active_profile() -> str:
    return os.environ.get("QUANT_PROFILE", PROFILE_OPS)
