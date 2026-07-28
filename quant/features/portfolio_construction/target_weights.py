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
    strategy_cfg: dict[str, Any] | None = None,
    portfolio_cfg: dict[str, Any] | None = None,
    previous_codes: set[str] | list[str] | None = None,
) -> pd.DataFrame:
    strategy_cfg = strategy_cfg or {}
    portfolio_cfg = portfolio_cfg or strategy_cfg
    n_hold = int(strategy_cfg.get("n_holdings", 40))
    factor_weights = strategy_cfg.get("factor_weights")
    mode = str(portfolio_cfg.get("rebalance_mode", "full")).lower()
    if mode == "hold_review":
        return signals_to_hold_review_weights(
            prices,
            signals,
            n_holdings=n_hold,
            hold_buffer=int(portfolio_cfg.get("hold_buffer", 0)),
            factor_weights=factor_weights,
        )
    return signals_to_target_weights(
        prices,
        signals,
        n_holdings=n_hold,
        previous_codes=previous_codes,
        factor_weights=factor_weights,
    )
