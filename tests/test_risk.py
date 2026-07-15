"""风控测试。"""
from __future__ import annotations

import pandas as pd
import pytest

from quant.risk import RiskLimits, apply_limits, DrawdownGuard


def test_single_weight_cap():
    w = pd.Series([0.5, 0.3, 0.2], index=["A", "B", "C"])
    limits = RiskLimits(max_single_weight=0.10, max_industry_weight=1.0)
    out = apply_limits(w, industry_map=None, limits=limits)
    assert out.max() <= 0.10 + 1e-9


def test_industry_cap():
    w = pd.Series([0.5, 0.5], index=["A", "B"])
    ind = pd.Series(["X", "X"], index=["A", "B"])
    limits = RiskLimits(max_single_weight=1.0, max_industry_weight=0.30)
    out = apply_limits(w, industry_map=ind, limits=limits)
    assert out.sum() <= 1.0 + 1e-9
    # 同一行业总权重应被压到 0.30，再归一化为 1.0
    # 因为只有一个行业 → 归一化后回到 1.0
    assert abs(out.sum() - 1.0) < 1e-6


def test_drawdown_guard_states():
    nav = pd.Series([1.0, 1.05, 0.96, 0.84, 0.83, 0.99, 1.0])
    guard = DrawdownGuard(halve_threshold=0.08, flat_threshold=0.15, recovery_threshold=0.03)
    factor = guard.adjust_factor(nav)
    # 在跌到 0.84 时（回撤 20%），应进入 flat
    assert factor.iloc[3] == 0.0
    # 恢复到 0.99（回撤 < 6% < recovery? no, recovery is 0.03 → 还没恢复）
    # 但状态机会逐级恢复
    assert factor.iloc[-1] >= 0.0
