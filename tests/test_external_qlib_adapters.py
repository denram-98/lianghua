"""Qlib KMID2/RSV20 本地适配必须忠实、确定且时间安全。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pandas.testing as pdt
import pytest

from quant.factors.external import load_external_factor_catalog
from quant.factors.external.adapters import qlib_kmid2, qlib_rsv20
from quant.factors.external.context import PIT_MEMBERSHIP_COLUMN


def _kmid_prices() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2025-01-02"] * 4),
            "code": ["A", "B", "C", "OUT"],
            "open": [10.0, 10.0, 10.0, 10.0],
            "high": [11.0, 11.0, 13.0, 100.0],
            "low": [7.0, 9.0, 9.0, 1.0],
            "close": [9.0, 10.0, 11.0, 99.0],
            PIT_MEMBERSHIP_COLUMN: [True, True, True, False],
        }
    )


def _rsv_prices(days: int = 21) -> pd.DataFrame:
    dates = pd.date_range("2025-01-02", periods=days, freq="B")
    rows: list[dict] = []
    final_close = {"A": 1.0, "B": 5.0, "C": 9.0}
    for code in ("A", "B", "C"):
        for index, date in enumerate(dates):
            rows.append(
                {
                    "date": date,
                    "code": code,
                    "high": 10.0,
                    "low": 0.0,
                    "close": (
                        final_close[code]
                        if index == 19
                        else 5.0
                    ),
                    PIT_MEMBERSHIP_COLUMN: True,
                }
            )
    return pd.DataFrame(rows)


def test_kmid2_matches_fixed_qlib_formula_and_pit_cross_section() -> None:
    prices = _kmid_prices()
    original = prices.copy(deep=True)

    result = qlib_kmid2(prices, {})
    values = result.set_index("code")["value"]

    assert values["A"] == pytest.approx(-1.0)
    assert values["B"] == pytest.approx(0.0)
    assert values["C"] == pytest.approx(1.0)
    assert np.isnan(values["OUT"])
    pdt.assert_frame_equal(prices, original)


def test_rsv20_uses_inclusive_trailing_window_and_full_warmup() -> None:
    result = qlib_rsv20(_rsv_prices(), {"window": 20})
    twentieth_date = sorted(result["date"].unique())[19]
    twentieth = result[result["date"] == twentieth_date]
    values = twentieth.set_index("code")["value"]

    assert result.groupby("code").head(19)["value"].isna().all()
    assert values["A"] == pytest.approx(-1.0)
    assert values["B"] == pytest.approx(0.0)
    assert values["C"] == pytest.approx(1.0)


def test_qlib_adapters_are_deterministic_and_future_safe() -> None:
    prices = _rsv_prices()
    baseline = qlib_rsv20(prices, {"window": 20}).sort_values(
        ["date", "code"]
    )
    shuffled = qlib_rsv20(
        prices.sample(frac=1.0, random_state=7),
        {"window": 20},
    ).sort_values(["date", "code"])
    pdt.assert_frame_equal(
        baseline.reset_index(drop=True),
        shuffled.reset_index(drop=True),
    )

    changed = prices.copy()
    last_date = changed["date"].max()
    changed.loc[changed["date"] == last_date, "close"] = [100.0, -50.0, 20.0]
    causal = qlib_rsv20(changed, {"window": 20}).sort_values(
        ["date", "code"]
    )
    pdt.assert_frame_equal(
        baseline[baseline["date"] < last_date].reset_index(drop=True),
        causal[causal["date"] < last_date].reset_index(drop=True),
    )


def test_rsv20_propagates_incomplete_window_without_infinity() -> None:
    prices = _rsv_prices(days=20)
    prices.loc[
        (prices["code"] == "A") & (prices["date"] == prices["date"].iloc[3]),
        "high",
    ] = np.nan

    result = qlib_rsv20(prices, {"window": 20})
    final = result[result["date"] == result["date"].max()]

    assert np.isnan(final.set_index("code").loc["A", "value"])
    assert not np.isinf(result["value"].dropna()).any()


def test_qlib_catalog_entries_are_computable_but_remain_strategy_isolated() -> None:
    catalog = load_external_factor_catalog(
        "research/config/external_factors.yaml"
    )
    factors = {
        factor.upstream_id: factor
        for factor in catalog.factors
        if factor.source_id == "microsoft_qlib"
    }

    assert set(factors) == {"KMID2", "RSV20"}
    assert factors["KMID2"].adapter == "qlib_kmid2"
    assert factors["RSV20"].adapter == "qlib_rsv20"
    assert factors["KMID2"].adapter == "qlib_kmid2"
    for factor in factors.values():
        assert factor.version == "1.0.0"
        assert factor.proposed_version is None
        assert factor.proposed_adapter is None
        assert factor.lifecycle_status == "admission_evaluated"
        assert factor.allowed_in_strategy is False
        assert not factor.review_blockers
