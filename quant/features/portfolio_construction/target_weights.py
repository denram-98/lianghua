"""按策略配置选择全量调仓或持有审查权重。"""
from __future__ import annotations

from typing import Any

import pandas as pd

from .hold_review import signals_to_hold_review_weights
from .weight_builder import signals_to_target_weights


def build_target_weights(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    *,
    strategy_cfg: dict[str, Any],
) -> pd.DataFrame:
    n_hold = int(strategy_cfg.get("n_holdings", 40))
    mode = str(strategy_cfg.get("rebalance_mode", "full")).lower()
    if mode == "hold_review":
        return signals_to_hold_review_weights(
            prices,
            signals,
            n_holdings=n_hold,
            hold_buffer=int(strategy_cfg.get("hold_buffer", 0)),
        )
    return signals_to_target_weights(prices, signals, n_holdings=n_hold)
