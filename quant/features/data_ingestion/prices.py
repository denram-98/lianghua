"""实验配置驱动的行情加载与股票池构建。"""
from __future__ import annotations

import pandas as pd

from quant.common.config import (
    PROFILE_OPS,
    get_repo_root,
    load_experiment,
    load_profile_yaml,
    resolve_repo_path,
)
from quant.data import (
    CSVLoader,
    apply_point_in_time_membership,
    clean_prices,
    load_membership_evidence,
)
from quant.data.financials import (
    attach_financial_panel,
    attach_financials_from_cache,
)
from quant.data.resample import (
    aggregate_intraday_to_daily,
    is_intraday_prices,
    trim_incomplete_latest_sessions,
)

from .loader_factory import build_real_data_loader_from_experiment


def load_prices_from_experiment(
    profile: str = PROFILE_OPS,
    *,
    require_pit_membership: bool | None = None,
    cache_file_override: str | None = None,
    attach_financials: bool | None = None,
) -> pd.DataFrame:
    exp = load_experiment(profile)
    d = exp["data"]
    loader_type = d.get("loader", "real")

    if loader_type == "csv":
        loader = CSVLoader(
            data_dir=get_repo_root() / d.get("csv_dir", "data/prices"),
            filename=str(
                cache_file_override
                if cache_file_override is not None
                else d.get("cache_file", "prices.parquet")
            ),
        )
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
    coverage = d.get("coverage") or {}
    membership_cfg = coverage.get("membership") or {}
    apply_membership = (
        membership_cfg.get("required", False)
        if require_pit_membership is None
        else bool(require_pit_membership)
    )
    if apply_membership:
        panel_value = membership_cfg.get("panel_path")
        receipt_value = membership_cfg.get("receipt_path")
        if not panel_value or not receipt_value:
            raise ValueError(
                "研究 PIT membership 缺少 panel_path/receipt_path"
            )
        membership, _ = load_membership_evidence(
            resolve_repo_path(str(panel_value)),
            receipt_path=resolve_repo_path(str(receipt_value)),
            expected_universe=str(d.get("universe", "")),
            expected_provider=str(
                membership_cfg.get("provider", "baostock")
            ),
        )
        prices = apply_point_in_time_membership(prices, membership)
    if d.get("trim_incomplete_tail", False):
        prices = trim_incomplete_latest_sessions(
            prices,
            min_cross_section_ratio=float(
                d.get("min_cross_section_ratio", 0.90)
            ),
        )
    financial = d.get("financial") or {}
    financial_enabled = (
        bool(financial.get("enabled", False))
        if attach_financials is None
        else bool(attach_financials)
    )
    financial_panel = financial.get("panel_path")
    financial_cache = financial.get("cache_path")
    if financial_enabled and financial_panel:
        prices = attach_financial_panel(
            prices,
            resolve_repo_path(str(financial_panel)),
            announcement_lag_days=int(
                financial.get("announcement_lag_days", 1)
            ),
            strict=bool(financial.get("required", True)),
        )
    elif financial_enabled and financial_cache:
        prices = attach_financials_from_cache(
            prices,
            resolve_repo_path(str(financial_cache)),
            strict=bool(financial.get("required", True)),
        )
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
