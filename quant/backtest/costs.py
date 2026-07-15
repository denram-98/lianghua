"""交易成本模型。

A 股保守默认：
    commission     = 万 2.5（双边）
    stamp_tax      = 千分之 1（仅卖出）
    slippage_bps   = 10 bps（单边）
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CostModel:
    commission: float = 2.5e-4      # 双边佣金
    stamp_tax: float = 1e-3         # 卖出印花税
    slippage_bps: float = 10.0      # 单边滑点（bps）
    min_commission: float = 5.0     # 最低佣金（元，针对每笔订单）

    def cost_rate(self, side: str) -> float:
        """单笔交易的相对成本率（不含最低佣金）。

        side: 'buy' 或 'sell'
        """
        slip = self.slippage_bps / 1e4
        if side == "buy":
            return self.commission + slip
        elif side == "sell":
            return self.commission + self.stamp_tax + slip
        raise ValueError(f"unknown side: {side}")

    def turnover_cost(self, turnover: float) -> float:
        """根据"组合权重变化绝对值之和"估算成本占组合净值的比例。

        近似：每个被买入的权重 * (commission+slip) + 每个被卖出的权重 * (commission+slip+stamp)。
        简化处理：买卖各占 turnover 的一半。
        """
        half = turnover / 2.0
        return half * self.cost_rate("buy") + half * self.cost_rate("sell")
