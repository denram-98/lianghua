"""final work 编排层公共工具（薄封装，实现见 quant.features）。"""

from __future__ import annotations



import sys
from pathlib import Path

from typing import Any



import pandas as pd



FW_ROOT = Path(__file__).resolve().parents[1]

REPO_ROOT = FW_ROOT.parent

CONFIG_DIR = FW_ROOT / "config"

REPORTS_DIR = FW_ROOT / "reports"



if str(REPO_ROOT) not in sys.path:

    sys.path.insert(0, str(REPO_ROOT))



from quant.common.config import get_fw_config_dir, load_experiment as _load_experiment

from quant.common.config import load_fw_yaml as load_yaml

from quant.features.data_ingestion import (

    build_tradable_universe,

    load_prices_from_experiment,

    precheck_data,

)

from quant.features.ops_orchestration.reports import ensure_report_dir

from quant.features.portfolio_construction import (

    build_target_weights,

    make_cost_model,

    make_risk_limits,

    normalize_signals,

    signals_to_target_weights,

)

from quant.features.signal_generation import make_strategy



# 兼容旧 import 路径

load_prices = load_prices_from_experiment





def load_experiment() -> dict[str, Any]:

    return _load_experiment()





__all__ = [

    "FW_ROOT",

    "REPO_ROOT",

    "CONFIG_DIR",

    "REPORTS_DIR",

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

