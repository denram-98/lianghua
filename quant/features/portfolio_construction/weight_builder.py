"""信号 → 目标权重（生产唯一实现）。"""
from __future__ import annotations

import pandas as pd

from quant.risk import apply_limits

from .limits import make_risk_limits


def normalize_signals(signals: pd.DataFrame) -> pd.DataFrame:
    if "score" in signals.columns:
        return signals
    for col in ("mom", "final_score"):
        if col in signals.columns:
            return signals.rename(columns={col: "score"})
    extra = [c for c in signals.columns if c not in ("date", "code")]
    if extra:
        return signals.rename(columns={extra[0]: "score"})
    raise ValueError("signals 中未找到可排序得分列")


def signals_to_target_weights(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    *,
    n_holdings: int,
) -> pd.DataFrame:
    signals = normalize_signals(signals)
    limits = make_risk_limits()
    industry_map = prices.drop_duplicates("code").set_index("code")["industry"]
    merged = signals.merge(
        prices[["date", "code", "tradeable", "industry"]],
        on=["date", "code"],
        how="left",
    )
    rows: list[dict] = []
    for dt, g in merged.groupby("date"):
        g = g[g["tradeable"].fillna(False)]
        if g.empty:
            continue
        ranked = g.nlargest(n_holdings, "score")
        if ranked.empty:
            continue
        w = pd.Series(1.0 / len(ranked), index=ranked["code"].values)
        w = apply_limits(w, industry_map=industry_map.reindex(w.index), limits=limits)
        for code, weight in w.items():
            rows.append({"date": dt, "code": code, "weight": float(weight)})
    return pd.DataFrame(rows)
