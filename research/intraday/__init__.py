"""research 日内专用：读数、股票池、权重（不影响 ops）。"""
from __future__ import annotations

import pandas as pd

from quant.common.config import PROFILE_RESEARCH, get_repo_root, load_profile_yaml
from quant.data import CSVLoader, clean_prices
from quant.data.universe import build_universe
from quant.features.portfolio_construction.limits import make_risk_limits
from quant.risk import apply_limits


def load_intraday_experiment() -> dict:
    return load_profile_yaml("experiment_intraday.yaml", PROFILE_RESEARCH)


def load_intraday_prices() -> pd.DataFrame:
    exp = load_intraday_experiment()
    d = exp["data"]
    loader = CSVLoader(data_dir=get_repo_root() / d.get("csv_dir", "data/prices_baostock"))
    prices = loader.load_prices(d["start"], d.get("end"))
    prices = clean_prices(prices)
    prices["date"] = pd.to_datetime(prices["date"])
    if d.get("max_stocks"):
        codes = sorted(prices["code"].unique())[: int(d["max_stocks"])]
        prices = prices[prices["code"].isin(codes)]
    return prices.reset_index(drop=True)


def build_intraday_universe(prices: pd.DataFrame) -> pd.DataFrame:
    """按日流动性过滤，映射到每根分钟 bar。"""
    u = load_intraday_experiment().get("universe", {})
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    frame["session"] = frame["date"].dt.normalize()

    daily = (
        frame.groupby(["code", "session"], as_index=False)
        .agg(
            amount=("amount", "sum"),
            is_suspended=("is_suspended", "max"),
            is_st=("is_st", "last"),
            industry=("industry", "last"),
        )
        .rename(columns={"session": "date"})
    )
    daily = build_universe(
        daily,
        min_amount=float(u.get("min_amount", 1e6)),
        min_amount_window=int(u.get("min_amount_window", 20)),
        exclude_st=bool(u.get("exclude_st", True)),
        exclude_suspended=bool(u.get("exclude_suspended", True)),
        min_history_days=int(u.get("min_history_days", 20)),
    )
    daily = daily.rename(columns={"date": "session"})
    out = frame.merge(
        daily[["code", "session", "tradeable", "industry"]],
        on=["code", "session"],
        how="left",
        suffixes=("", "_daily"),
    )
    if "industry_daily" in out.columns:
        out["industry"] = out["industry_daily"].fillna(out.get("industry", "UNKNOWN"))
        out = out.drop(columns=["industry_daily"])
    out["tradeable"] = out["tradeable"].fillna(False)
    return out.drop(columns=["session"]).reset_index(drop=True)


def intraday_signals_to_weights(
    prices: pd.DataFrame,
    signals: pd.DataFrame,
    *,
    n_holdings: int,
) -> pd.DataFrame:
    score_col = "score" if "score" in signals.columns else "mom"
    limits = make_risk_limits(profile=PROFILE_RESEARCH)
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
        ranked = g.nlargest(n_holdings, score_col)
        if ranked.empty:
            continue
        w = pd.Series(1.0 / len(ranked), index=ranked["code"].values)
        w = apply_limits(w, industry_map=industry_map.reindex(w.index), limits=limits)
        for code, weight in w.items():
            rows.append({"date": dt, "code": code, "weight": float(weight)})
    return pd.DataFrame(rows)
