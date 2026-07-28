"""因子框架基类。

所有因子输出统一为 long-form：[date, code, factor_value]
便于后续中性化、合成、回测对齐。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

import pandas as pd


@dataclass
class Factor:
    name: str
    func: Callable[[pd.DataFrame], pd.DataFrame]

    def compute(self, prices: pd.DataFrame) -> pd.DataFrame:
        out = self.func(prices)
        if not {"date", "code", "value"}.issubset(out.columns):
            raise ValueError(f"Factor {self.name} must return columns date/code/value")
        out = out.rename(columns={"value": self.name})
        return out[["date", "code", self.name]]


def compose_factors(
    factors: Iterable[pd.DataFrame],
    on: list[str] | None = None,
    weights: dict[str, float] | None = None,
    *,
    require_complete: bool = False,
) -> pd.DataFrame:
    """把多个因子按列合并并按权重合成 final_score。

    每个输入 DataFrame 应包含 [date, code, <factor_name>]，且 factor 列已做
    截面 z-score（推荐先经 neutralize 处理）。
    """
    on = on or ["date", "code"]
    iterator = iter(factors)
    merged = next(iterator).copy()
    for f in iterator:
        merged = merged.merge(f, on=on, how="outer")

    factor_cols = [c for c in merged.columns if c not in on]
    w = {c: 1.0 / len(factor_cols) for c in factor_cols}
    if weights:
        w.update(weights)

    positive = [c for c in factor_cols if float(w.get(c, 0.0)) > 0]
    if not positive:
        raise ValueError("至少需要一个正权重因子")
    total = sum(float(w[c]) for c in positive)
    normalized = {c: float(w[c]) / total for c in positive}
    merged["score"] = sum(
        merged[c].fillna(0.0) * normalized[c] for c in positive
    )
    if require_complete:
        merged.loc[merged[positive].isna().any(axis=1), "score"] = pd.NA
    return merged
