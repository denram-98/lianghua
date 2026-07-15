"""目标权重与实际持仓偏离（盘后复盘）。"""
from __future__ import annotations

import pandas as pd


def weight_drift_top5(
    target_weights: pd.DataFrame,
    state_holdings: dict[str, float],
    prices_close: pd.Series | None,
) -> list[tuple[str, float, float, float]]:
    if target_weights.empty:
        return []
    tgt = target_weights.set_index("code")["weight"].to_dict()
    actual: dict[str, float] = {}
    if state_holdings and prices_close is not None:
        vals = {
            c: state_holdings.get(c, 0) * float(prices_close.get(c, 0) or 0)
            for c in state_holdings
        }
        total = sum(vals.values()) or 1.0
        actual = {c: v / total for c, v in vals.items()}
    drifts = []
    for code in set(tgt) | set(actual):
        tw = tgt.get(code, 0.0)
        aw = actual.get(code, 0.0)
        drifts.append((code, aw, tw, abs(aw - tw)))
    drifts.sort(key=lambda x: x[3], reverse=True)
    return drifts[:5]
