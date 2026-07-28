"""持有审查：每日检查持仓是否仍值得保留，仅卖出掉队标的并补缺。"""
from __future__ import annotations

import pandas as pd

from quant.risk import apply_limits

from .limits import make_risk_limits
from .weight_builder import (
    TARGET_WEIGHT_COLUMNS,
    _rank_tradeable_day,
    explained_weight_rows,
    normalize_signals,
)


def _merge_tradeable_scores(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
) -> pd.DataFrame:
    signals = normalize_signals(signals)
    return signals.merge(
        prices[["date", "code", "tradeable", "industry"]],
        on=["date", "code"],
        how="left",
    )


def _rank_day(g: pd.DataFrame) -> pd.DataFrame:
    return _rank_tradeable_day(g)


def _select_holdings(
    ranked: pd.DataFrame,
    *,
    previous_codes: set[str],
    n_holdings: int,
    hold_buffer: int,
) -> list[str]:
    """保留仍达标的旧仓，空位从高分新股补齐。"""
    if ranked.empty:
        return []

    rank_map = dict(zip(ranked["code"], ranked["rank"]))
    keep_threshold = n_holdings + max(0, hold_buffer)

    keep = [
        code
        for code in previous_codes
        if code in rank_map and rank_map[code] <= keep_threshold
    ]
    keep_set = set(keep)
    slots = max(0, n_holdings - len(keep))
    if slots > 0:
        newcomers = ranked[~ranked["code"].isin(keep_set)].head(slots)["code"].tolist()
        keep.extend(newcomers)

    return keep[:n_holdings]


def _codes_to_weight_rows(
    dt: pd.Timestamp,
    codes: list[str],
    *,
    ranked: pd.DataFrame,
    previous_codes: set[str],
    industry_map: pd.Series,
    limits,
    factor_weights: dict[str, float] | None,
) -> list[dict]:
    if not codes:
        return []
    w = pd.Series(1.0 / len(codes), index=codes)
    w = apply_limits(w, industry_map=industry_map.reindex(w.index), limits=limits)
    return explained_weight_rows(
        dt,
        ranked,
        w,
        previous_codes=previous_codes,
        factor_weights=factor_weights,
        hold_review=True,
    )


def hold_review_weights_for_date(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    signal_date: pd.Timestamp,
    *,
    previous_codes: set[str] | list[str] | None = None,
    n_holdings: int,
    hold_buffer: int = 0,
    factor_weights: dict[str, float] | None = None,
) -> pd.DataFrame:
    """单日持有审查：基于昨日持仓与当日得分，输出目标权重。"""
    merged = _merge_tradeable_scores(prices, signals)
    dt = pd.Timestamp(signal_date)
    g = merged[merged["date"] == dt]
    ranked = _rank_day(g)
    prev = set(previous_codes or [])
    codes = _select_holdings(
        ranked,
        previous_codes=prev,
        n_holdings=n_holdings,
        hold_buffer=hold_buffer,
    )
    limits = make_risk_limits()
    industry_map = prices.drop_duplicates("code").set_index("code")["industry"]
    rows = _codes_to_weight_rows(
        dt,
        codes,
        ranked=ranked,
        previous_codes=prev,
        industry_map=industry_map,
        limits=limits,
        factor_weights=factor_weights,
    )
    return pd.DataFrame(rows, columns=TARGET_WEIGHT_COLUMNS)


def signals_to_hold_review_weights(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    *,
    n_holdings: int,
    hold_buffer: int = 0,
    factor_weights: dict[str, float] | None = None,
) -> pd.DataFrame:
    """全历史逐日持有审查（回测/仿真用）。"""
    merged = _merge_tradeable_scores(prices, signals)
    limits = make_risk_limits()
    industry_map = prices.drop_duplicates("code").set_index("code")["industry"]

    holdings: set[str] = set()
    rows: list[dict] = []
    for dt in sorted(merged["date"].unique()):
        ranked = _rank_day(merged[merged["date"] == dt])
        previous = set(holdings)
        codes = _select_holdings(
            ranked,
            previous_codes=previous,
            n_holdings=n_holdings,
            hold_buffer=hold_buffer,
        )
        holdings = set(codes)
        rows.extend(
            _codes_to_weight_rows(
                pd.Timestamp(dt),
                codes,
                ranked=ranked,
                previous_codes=previous,
                industry_map=industry_map,
                limits=limits,
                factor_weights=factor_weights,
            )
        )
    return pd.DataFrame(rows, columns=TARGET_WEIGHT_COLUMNS)
