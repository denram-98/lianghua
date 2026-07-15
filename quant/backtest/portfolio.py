"""组合构建：把因子打分转化为目标权重（研究/回测辅助）。

生产流水线目标权重请使用：
``quant.features.portfolio_construction.signals_to_target_weights``
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def score_to_weights(
    score: pd.Series,
    *,
    method: str = "top_n",
    n: int = 50,
    long_only: bool = True,
) -> pd.Series:
    """单一截面：把分数转换为权重。

    method:
        'top_n':       Top N 等权
        'rank_linear': 按排名线性加权
        'zscore':      按 z-score 权重（多空）
    """
    s = score.dropna()
    if s.empty:
        return pd.Series(dtype=float)

    if method == "top_n":
        winners = s.nlargest(n).index
        w = pd.Series(0.0, index=s.index)
        if len(winners) > 0:
            w.loc[winners] = 1.0 / len(winners)
        return w.reindex(score.index).fillna(0.0)

    if method == "rank_linear":
        ranks = s.rank(pct=True) - 0.5
        if long_only:
            ranks = ranks.clip(lower=0.0)
        w = ranks / ranks.abs().sum() if ranks.abs().sum() > 0 else ranks * 0
        return w.reindex(score.index).fillna(0.0)

    if method == "zscore":
        mu = s.mean()
        sd = s.std()
        z = (s - mu) / (sd if sd > 0 else 1.0)
        if long_only:
            z = z.clip(lower=0.0)
        w = z / z.abs().sum() if z.abs().sum() > 0 else z * 0
        return w.reindex(score.index).fillna(0.0)

    raise ValueError(f"unknown method: {method}")


def target_weights_top_n(
    score_df: pd.DataFrame,
    *,
    n: int = 50,
    score_col: str = "score",
    date_col: str = "date",
    code_col: str = "code",
    tradeable_col: str | None = "tradeable",
) -> pd.DataFrame:
    """跨日期：Top N 等权目标权重。

    返回 long-form: [date, code, weight]
    """
    df = score_df.copy()
    if tradeable_col and tradeable_col in df.columns:
        df = df[df[tradeable_col].fillna(False)]

    df = df.dropna(subset=[score_col])

    parts = []
    for dt, g in df.groupby(date_col):
        winners = g.nlargest(n, score_col)
        if winners.empty:
            continue
        w = pd.DataFrame({
            date_col: dt,
            code_col: winners[code_col].values,
            "weight": 1.0 / len(winners),
        })
        parts.append(w)
    if not parts:
        return pd.DataFrame(columns=[date_col, code_col, "weight"])
    return pd.concat(parts, ignore_index=True)
