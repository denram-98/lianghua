"""组合层风控：限额裁剪。

设计原则：信号只决定"想要的"，风控决定"允许的"。两者代码上完全隔离。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class RiskLimits:
    max_single_weight: float = 0.05       # 单票不超过 5%
    max_industry_weight: float = 0.30     # 单一行业不超过 30%
    min_holdings: int = 20                # 最少持仓
    gross_leverage: float = 1.0           # 总杠杆（long-only 时 = 总持仓权重）


def apply_limits(
    weights: pd.Series,
    *,
    industry_map: pd.Series | None = None,
    limits: RiskLimits | None = None,
) -> pd.Series:
    """对单一截面权重应用限额。

    设计原则：
        - 单票上限是**硬约束**：即使归一化也不允许超过。
        - 行业上限是相对约束：行业内部按比例缩小，缩小后整组归一化。
        - 归一化目标 = min(gross_leverage, max_single_weight * n_positive_positions)。

    步骤：
        1. 行业上限缩放（向下）
        2. 归一化到 min(gross_leverage, 单票上限 * 持仓数)
        3. 迭代单票上限裁剪 + 余额再分配
    """
    limits = limits or RiskLimits()
    w = weights.copy().fillna(0.0)

    if w.abs().sum() < 1e-12:
        return w

    if industry_map is not None:
        df = pd.DataFrame({"w": w, "industry": industry_map.reindex(w.index)})
        ind_sum = df.groupby("industry")["w"].transform("sum")
        scale = (limits.max_industry_weight / ind_sum).clip(upper=1.0)
        w = w * scale.fillna(1.0)

    n_pos = int((w > 0).sum())
    if n_pos == 0:
        return w
    target = min(limits.gross_leverage, limits.max_single_weight * n_pos)
    total = w.sum()
    if total > 1e-12 and target > 0:
        w = w * (target / total)

    cap = limits.max_single_weight
    eps = 1e-12
    for _ in range(50):
        excess_mask = w > cap + eps
        if not excess_mask.any():
            break
        excess = float((w[excess_mask] - cap).sum())
        w[excess_mask] = cap
        free_mask = (w < cap - eps) & (w > 0)
        if not free_mask.any() or excess <= eps:
            break
        free_total = float(w[free_mask].sum())
        if free_total <= eps:
            w.loc[free_mask] = excess / int(free_mask.sum())
        else:
            w.loc[free_mask] = w.loc[free_mask] + excess * (w.loc[free_mask] / free_total)

    return w
