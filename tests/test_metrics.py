"""绩效指标测试。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.metrics import (
    annualized_return,
    annualized_volatility,
    sharpe_ratio,
    max_drawdown,
    performance_summary,
)


def test_zero_returns():
    s = pd.Series([0.0] * 100)
    assert annualized_return(s) == 0.0
    assert annualized_volatility(s) == 0.0
    assert sharpe_ratio(s) == 0.0
    assert max_drawdown(s) == 0.0


def test_constant_positive_returns():
    s = pd.Series([0.001] * 252)
    assert annualized_return(s) == pytest.approx(0.252)
    assert annualized_volatility(s) == pytest.approx(0.0, abs=1e-12)


def test_max_drawdown_basic():
    s = pd.Series([0.1, -0.5, 0.0, 0.0])
    mdd = max_drawdown(s)
    assert mdd < 0


def test_performance_summary_keys():
    s = pd.Series(np.random.RandomState(0).normal(0.0005, 0.01, size=300))
    summary = performance_summary(s)
    expected = {
        "annual_return", "annual_volatility", "sharpe", "sortino",
        "max_drawdown", "calmar", "win_rate", "n_days",
    }
    assert expected.issubset(set(summary.index))
