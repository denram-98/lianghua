"""回撤熔断。

经典做法：组合从历史高点回撤超过阈值即降仓。
工程上做成"状态机"：normal → halved → flat，恢复后逐级恢复。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class DrawdownGuard:
    halve_threshold: float = 0.08    # 回撤 > 8% 减半
    flat_threshold: float = 0.15     # 回撤 > 15% 清仓
    recovery_threshold: float = 0.03 # 回撤恢复到 < 3% 解除限制

    def adjust_factor(self, nav: pd.Series) -> pd.Series:
        """返回每日的"允许仓位系数"（0.0 ~ 1.0）。"""
        peak = nav.cummax()
        dd = nav / peak - 1.0  # 负数
        state = pd.Series(1.0, index=nav.index)
        cur = 1.0
        for dt, val in dd.items():
            depth = -val
            if depth >= self.flat_threshold:
                cur = 0.0
            elif depth >= self.halve_threshold and cur > 0.5:
                cur = 0.5
            elif depth <= self.recovery_threshold and cur < 1.0:
                cur = min(1.0, cur + 0.25)
            state.loc[dt] = cur
        return state
