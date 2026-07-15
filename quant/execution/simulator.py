"""订单撮合模拟器。

与回测引擎相互独立：引擎处理"组合层" T+1 成交，simulator 处理
"单笔订单"的细节（参与率、冲击成本、是否撮合得到）。

阶段 4 后建议把回测引擎的成交部分替换为本模块的逐笔模拟。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class ExecutionSimulator:
    max_participation: float = 0.10        # 单票成交不超过当日成交量的比例
    impact_bps_per_pct: float = 5.0        # 每参与 1% 加 5 bps 冲击成本
    base_slippage_bps: float = 5.0

    def simulate_order(
        self,
        side: str,
        target_shares: float,
        day_volume: float,
        ref_price: float,
    ) -> dict:
        """模拟单笔大单的成交细节。

        返回:
            executed_shares: 实际成交股数
            executed_price:  实际成交价（含冲击 + 基础滑点）
            unfilled_shares: 未成交股数
        """
        if day_volume <= 0 or target_shares <= 0:
            return {
                "executed_shares": 0.0,
                "executed_price": ref_price,
                "unfilled_shares": target_shares,
            }
        max_shares = day_volume * self.max_participation
        executed = min(target_shares, max_shares)
        participation = executed / day_volume
        impact_bps = self.base_slippage_bps + self.impact_bps_per_pct * (participation * 100)
        slip = impact_bps / 1e4
        if side == "buy":
            px = ref_price * (1 + slip)
        else:
            px = ref_price * (1 - slip)
        return {
            "executed_shares": float(executed),
            "executed_price": float(px),
            "unfilled_shares": float(target_shares - executed),
            "participation": float(participation),
            "impact_bps": float(impact_bps),
        }
