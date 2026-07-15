"""research 编排层公共工具（profile=research）。"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd

RESEARCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = RESEARCH_ROOT.parent
CONFIG_DIR = RESEARCH_ROOT / "config"
REPORTS_DIR = RESEARCH_ROOT / "reports"
PROFILE = "research"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from quant.common.config import load_experiment as _load_experiment
from quant.common.config import load_profile_yaml as load_yaml
from quant.features.data_ingestion import (
    build_tradable_universe as _build_tradable_universe,
    load_prices_from_experiment,
    precheck_data,
)
from quant.features.ops_orchestration.reports import ensure_report_dir as _ensure_report_dir
from quant.features.portfolio_construction import (
    build_target_weights,
    make_cost_model as _make_cost_model,
    make_risk_limits as _make_risk_limits,
    normalize_signals,
    signals_to_target_weights,
)
from quant.features.signal_generation import make_strategy as _make_strategy


def load_experiment() -> dict[str, Any]:
    return _load_experiment(PROFILE)


def load_prices() -> pd.DataFrame:
    return load_prices_from_experiment(PROFILE)


def build_tradable_universe(prices: pd.DataFrame) -> pd.DataFrame:
    return _build_tradable_universe(prices, profile=PROFILE)


def make_strategy():
    return _make_strategy(PROFILE)


def make_cost_model(*, stress: bool = False):
    return _make_cost_model(stress=stress, profile=PROFILE)


def make_risk_limits():
    return _make_risk_limits(profile=PROFILE)


def ensure_report_dir(*parts: str) -> Path:
    return _ensure_report_dir(*parts, profile=PROFILE)


__all__ = [
    "RESEARCH_ROOT",
    "REPO_ROOT",
    "CONFIG_DIR",
    "REPORTS_DIR",
    "PROFILE",
    "load_yaml",
    "load_experiment",
    "load_prices",
    "build_tradable_universe",
    "make_strategy",
    "make_cost_model",
    "make_risk_limits",
    "normalize_signals",
    "signals_to_target_weights",
    "build_target_weights",
    "precheck_data",
    "ensure_report_dir",
]
