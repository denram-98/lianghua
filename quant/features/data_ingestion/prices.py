"""实验配置驱动的行情加载与股票池构建。"""
from __future__ import annotations

import pandas as pd

from quant.common.config import (
    PROFILE_OPS,
    get_repo_root,
    load_experiment,
    load_profile_yaml,
)
from quant.data import CSVLoader, clean_prices
from quant.data.resample import aggregate_intraday_to_daily, is_intraday_prices

from .loader_factory import build_real_data_loader_from_experiment


def load_prices_from_experiment(profile: str = PROFILE_OPS) -> pd.DataFrame:
    exp = load_experiment(profile)
    d = exp["data"]
    loader_type = d.get("loader", "real")

    if loader_type == "csv":
        loader = CSVLoader(data_dir=get_repo_root() / d.get("csv_dir", "data/prices"))
        prices = loader.load_prices(d["start"], d.get("end"))
    elif loader_type == "real":
        loader = build_real_data_loader_from_experiment(d)
        prices = loader.load_prices(d["start"], d.get("end"))
    else:
        raise ValueError(f"不支持的 loader: {loader_type}，仅允许 real/csv")

    prices = clean_prices(prices)
    aggregate = d.get("aggregate_intraday_to_daily", True)
    if aggregate and is_intraday_prices(prices):
        prices = aggregate_intraday_to_daily(prices)
    return prices


def build_tradable_universe(
    prices: pd.DataFrame,
    profile: str = PROFILE_OPS,
) -> pd.DataFrame:
    from quant.data import build_universe

    u = load_profile_yaml("universe.yaml", profile)
    return build_universe(
        prices,
        min_amount=float(u.get("min_amount", 1e7)),
        min_amount_window=int(u.get("min_amount_window", 20)),
        exclude_st=bool(u.get("exclude_st", True)),
        exclude_suspended=bool(u.get("exclude_suspended", True)),
        min_history_days=int(u.get("min_history_days", 60)),
    )
