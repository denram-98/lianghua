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


def test_normalize_signals_preserves_momentum_factor():
    signals = pd.DataFrame(
        {
            "date": [pd.Timestamp("2024-01-02")],
            "code": ["600519"],
            "mom": [1.25],
        }
    )

    out = normalize_signals(signals)

    assert out.loc[0, "score"] == 1.25
    assert out.loc[0, "mom"] == 1.25


def test_target_weights_explain_selection_and_factor_contribution(mock_prices):
    prices = mock_prices.copy()
    prices["tradeable"] = True
    dt = prices["date"].iloc[0]
    codes = prices["code"].unique()[:3]
    signals = pd.DataFrame(
        {
            "date": [dt] * 3,
            "code": codes,
            "score": [1.0, 0.8, 0.5],
            "mom": [2.0, 0.0, 0.0],
            "low_vol": [0.0, 3.0, 0.0],
            "value": [0.0, 0.0, 4.0],
        }
    )

    out = signals_to_target_weights(
        prices,
        signals,
        n_holdings=2,
        previous_codes={codes[1]},
        factor_weights={"mom": 0.5, "low_vol": 0.3, "value": 0.2},
    ).set_index("code")

    assert {
        "score",
        "rank",
        "momentum_score",
        "low_volatility_score",
        "financial_score",
        "was_held",
        "reason",
        "weight",
    }.issubset(out.columns)
    assert out.loc[codes[0], "rank"] == 1
    assert bool(out.loc[codes[0], "was_held"]) is False
    assert "新买入" in out.loc[codes[0], "reason"]
    assert "动量贡献最大" in out.loc[codes[0], "reason"]
    assert out.loc[codes[1], "rank"] == 2
    assert bool(out.loc[codes[1], "was_held"]) is True
    assert "继续持有" in out.loc[codes[1], "reason"]
    assert "低波动贡献最大" in out.loc[codes[1], "reason"]


def test_current_holdings_apply_to_latest_target_date(mock_prices):
    prices = mock_prices.copy()
    prices["tradeable"] = True
    dates = sorted(prices["date"].unique())[:2]
    codes = prices["code"].unique()[:3]
    signals = pd.DataFrame(
        [
            {"date": dates[0], "code": codes[0], "score": 3.0},
            {"date": dates[0], "code": codes[1], "score": 2.0},
            {"date": dates[0], "code": codes[2], "score": 1.0},
            {"date": dates[1], "code": codes[0], "score": 3.0},
            {"date": dates[1], "code": codes[2], "score": 2.0},
            {"date": dates[1], "code": codes[1], "score": 1.0},
        ]
    )

    out = signals_to_target_weights(
        prices,
        signals,
        n_holdings=2,
        previous_codes={codes[2]},
    )
    latest = out[out["date"] == pd.Timestamp(dates[1])].set_index("code")

    assert bool(latest.loc[codes[0], "was_held"]) is False
    assert bool(latest.loc[codes[2], "was_held"]) is True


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
