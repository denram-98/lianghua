"""功能聚合模块冒烟测试。"""
from __future__ import annotations

import pandas as pd

from quant.common.config import get_repo_root, load_data_config, load_experiment
from quant.features.data_ingestion import precheck_data
from quant.features.data_ingestion.loader_factory import (
    build_real_data_loader_from_data_cfg,
    build_real_data_loader_from_experiment,
)
from quant.features.portfolio_construction import (
    make_cost_model,
    make_risk_limits,
    normalize_signals,
    signals_to_target_weights,
)
from quant.features.risk_control import load_risk_limits_dict, weight_drift_top5
from quant.features.signal_generation import make_strategy


def test_common_config_loads():
    assert get_repo_root().exists()
    data_cfg = load_data_config()
    assert isinstance(data_cfg, dict)
    exp = load_experiment()
    assert "data" in exp
    assert "strategy" in exp


def test_loader_factory_from_configs():
    data_loader = build_real_data_loader_from_data_cfg()
    assert data_loader is not None
    exp_loader = build_real_data_loader_from_experiment()
    assert exp_loader is not None


def test_precheck_accepts_mock(mock_prices):
    errors = precheck_data(mock_prices, skip_staleness=True)
    assert errors == []


def test_precheck_ignores_optional_financial_nulls(mock_prices):
    import numpy as np

    prices = mock_prices.copy()
    prices["roe"] = np.nan
    prices["gross_margin"] = np.nan
    errors = precheck_data(prices, skip_staleness=True)
    assert errors == []


def test_weight_builder_on_mock(mock_prices):
    prices = mock_prices.copy()
    prices["tradeable"] = True
    dt = prices["date"].iloc[0]
    codes = prices["code"].unique()[:3]
    signals = pd.DataFrame(
        {"date": [dt] * len(codes), "code": codes, "score": [1.0, 0.8, 0.5]}
    )
    signals = normalize_signals(signals)
    tw = signals_to_target_weights(prices, signals, n_holdings=2)
    assert not tw.empty
    assert "weight" in tw.columns


def test_strategy_and_limits_factory():
    strat = make_strategy()
    assert strat is not None
    limits = make_risk_limits()
    assert limits.max_single_weight > 0
    cost = make_cost_model()
    assert cost.commission >= 0
    risk_dict = load_risk_limits_dict()
    assert isinstance(risk_dict, dict)


def test_weight_drift_empty():
    assert weight_drift_top5(pd.DataFrame(), {}, None) == []
