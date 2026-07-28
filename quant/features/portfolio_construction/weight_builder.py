"""信号 → 目标权重（生产唯一实现）。"""
from __future__ import annotations

import pandas as pd

from quant.risk import apply_limits

from .limits import make_risk_limits


TARGET_WEIGHT_COLUMNS = [
    "date",
    "code",
    "score",
    "rank",
    "momentum_score",
    "low_volatility_score",
    "financial_score",
    "was_held",
    "reason",
    "weight",
]

_FACTOR_SPECS = (
    ("mom", "momentum_score", "动量"),
    ("low_vol", "low_volatility_score", "低波动"),
    ("value", "financial_score", "财务"),
)


def normalize_signals(signals: pd.DataFrame) -> pd.DataFrame:
    if "score" in signals.columns:
        return signals
    for col in ("mom", "final_score"):
        if col in signals.columns:
            normalized = signals.copy()
            normalized["score"] = normalized[col]
            return normalized
    extra = [c for c in signals.columns if c not in ("date", "code")]
    if extra:
        normalized = signals.copy()
        normalized["score"] = normalized[extra[0]]
        return normalized
    raise ValueError("signals 中未找到可排序得分列")


def _rank_tradeable_day(g: pd.DataFrame) -> pd.DataFrame:
    ranked = g[g["tradeable"].fillna(False)].dropna(subset=["score"]).copy()
    if ranked.empty:
        return ranked
    ranked = ranked.sort_values(
        ["score", "code"], ascending=[False, True], kind="stable"
    ).reset_index(drop=True)
    ranked["rank"] = range(1, len(ranked) + 1)
    return ranked


def _factor_contribution_weights(
    available: list[str],
    factor_weights: dict[str, float] | None,
) -> dict[str, float]:
    if not available:
        return {}
    weights = {name: 1.0 / len(available) for name in available}
    if factor_weights:
        weights.update(
            {
                name: float(value)
                for name, value in factor_weights.items()
                if name in available
            }
        )
    positive = {name: value for name, value in weights.items() if value > 0}
    total = sum(positive.values())
    return {name: value / total for name, value in positive.items()} if total else {}


def _dominant_factor(
    row: pd.Series,
    factor_weights: dict[str, float] | None,
) -> str | None:
    available = [source for source, _, _ in _FACTOR_SPECS if source in row.index]
    weights = _factor_contribution_weights(available, factor_weights)
    contributions: list[tuple[float, str]] = []
    labels = {source: label for source, _, label in _FACTOR_SPECS}
    for source, weight in weights.items():
        value = pd.to_numeric(pd.Series([row.get(source)]), errors="coerce").iloc[0]
        if pd.notna(value):
            contributions.append((float(value) * weight, labels[source]))
    if not contributions:
        return None
    return max(contributions, key=lambda item: item[0])[1]


def explained_weight_rows(
    dt: pd.Timestamp,
    ranked: pd.DataFrame,
    weights: pd.Series,
    *,
    previous_codes: set[str],
    factor_weights: dict[str, float] | None = None,
    hold_review: bool = False,
) -> list[dict]:
    """把入选股票连同排名、因子分和可读原因写成目标名单行。"""
    if ranked.empty or weights.empty:
        return []
    by_code = ranked.drop_duplicates("code").set_index("code")
    rows: list[dict] = []
    for code, weight in weights.items():
        source = by_code.loc[code]
        was_held = code in previous_codes
        action = "继续持有" if was_held else "新买入"
        if was_held and hold_review:
            selection = "仍在保留范围内"
        elif was_held:
            selection = "仍在目标名单"
        else:
            selection = "进入目标名单"
        dominant = _dominant_factor(source, factor_weights)
        reason = f"{action}：综合排名第{int(source['rank'])}，{selection}"
        if dominant:
            reason += f"；{dominant}贡献最大"

        row = {
            "date": pd.Timestamp(dt),
            "code": code,
            "score": float(source["score"]),
            "rank": int(source["rank"]),
            "was_held": bool(was_held),
            "reason": reason,
            "weight": float(weight),
        }
        for factor_source, output_column, _ in _FACTOR_SPECS:
            row[output_column] = source.get(factor_source, pd.NA)
        rows.append(row)
    return rows


def signals_to_target_weights(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    *,
    n_holdings: int,
    previous_codes: set[str] | list[str] | None = None,
    factor_weights: dict[str, float] | None = None,
) -> pd.DataFrame:
    signals = normalize_signals(signals)
    limits = make_risk_limits()
    industry_map = prices.drop_duplicates("code").set_index("code")["industry"]
    merged = signals.merge(
        prices[["date", "code", "tradeable", "industry"]],
        on=["date", "code"],
        how="left",
    )
    current_holdings = None if previous_codes is None else set(previous_codes)
    previous: set[str] = set()
    rows: list[dict] = []
    grouped = sorted(merged.groupby("date"), key=lambda item: item[0])
    latest_date = grouped[-1][0] if grouped else None
    for dt, g in grouped:
        ranked = _rank_tradeable_day(g)
        selected = ranked.head(n_holdings)
        if selected.empty:
            continue
        w = pd.Series(1.0 / len(selected), index=selected["code"].values)
        w = apply_limits(w, industry_map=industry_map.reindex(w.index), limits=limits)
        explanation_previous = (
            current_holdings
            if current_holdings is not None and dt == latest_date
            else previous
        )
        rows.extend(
            explained_weight_rows(
                pd.Timestamp(dt),
                ranked,
                w,
                previous_codes=explanation_previous,
                factor_weights=factor_weights,
            )
        )
        previous = set(w.index)
    return pd.DataFrame(rows, columns=TARGET_WEIGHT_COLUMNS)
