"""外部横截面候选的 PIT membership 上下文。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.factors.external import (
    PIT_MEMBERSHIP_COLUMN,
    attach_pit_membership_context,
)
from quant.factors.external.adapters import (
    academic_bab,
    academic_high52w,
    academic_illiq,
    academic_retskew,
    academic_strev,
    vibe_inverse_volume_growth,
    vibe_long_term_reversal,
)


def _prices(periods: int = 8) -> pd.DataFrame:
    dates = pd.bdate_range("2024-01-02", periods=periods)
    rows: list[dict[str, object]] = []
    for number in range(4):
        for index, date in enumerate(dates):
            rows.append(
                {
                    "date": date,
                    "code": f"{number + 1:06d}",
                    "close": float(
                        10
                        + number
                        + index * (0.05 + number * 0.02)
                        + np.sin(index + number) * 0.1
                    ),
                    "volume": float(
                        1_000_000
                        + number * 100_000
                        + index * (1000 + number * 150)
                        + np.cos(index + number) * 20_000
                    ),
                }
            )
    return pd.DataFrame(rows)


def _membership(prices: pd.DataFrame) -> pd.DataFrame:
    return prices.loc[
        prices["code"].isin(["000001", "000002", "000003"]),
        ["date", "code"],
    ].reset_index(drop=True)


def test_attach_pit_context_marks_pairs_without_filtering_history() -> None:
    prices = _prices()
    before = prices.copy(deep=True)
    membership = _membership(prices)

    result, report = attach_pit_membership_context(prices, membership)

    assert len(result) == len(prices)
    assert result[PIT_MEMBERSHIP_COLUMN].dtype == bool
    assert int(result[PIT_MEMBERSHIP_COLUMN].sum()) == len(membership)
    assert not result.loc[
        result["code"].eq("000004"), PIT_MEMBERSHIP_COLUMN
    ].any()
    assert report["missing_membership_price_pairs"] == 0
    assert report["membership_dates"] == prices["date"].nunique()
    assert len(report["context_sha256"]) == 64
    assert report["auto_modify_strategy"] is False
    pd.testing.assert_frame_equal(prices, before)


def test_attach_pit_context_fails_closed_on_bad_evidence() -> None:
    prices = _prices()
    membership = _membership(prices)
    duplicate = pd.concat([membership, membership.iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match="重复 date\\+code"):
        attach_pit_membership_context(prices, duplicate)

    missing_price = prices.drop(
        prices[
            prices["date"].eq(membership.iloc[0]["date"])
            & prices["code"].eq(membership.iloc[0]["code"])
        ].index
    )
    with pytest.raises(ValueError, match="无行情的成员"):
        attach_pit_membership_context(missing_price, membership)

    missing_date = membership[
        membership["date"].ne(membership["date"].max())
    ]
    with pytest.raises(ValueError, match="日期不一致"):
        attach_pit_membership_context(prices, missing_date)


def test_bab_excludes_nonmembers_from_market_and_cross_section() -> None:
    prices = _prices()
    context, _ = attach_pit_membership_context(prices, _membership(prices))
    baseline = academic_bab(context, {"window": 3})

    corrupted = context.copy()
    outsider = corrupted["code"].eq("000004")
    corrupted.loc[outsider, "close"] *= np.linspace(1.0, 50.0, outsider.sum())
    changed = academic_bab(corrupted, {"window": 3})

    member_keys = context.loc[
        context[PIT_MEMBERSHIP_COLUMN], ["date", "code"]
    ]
    baseline_members = member_keys.merge(
        baseline, on=["date", "code"], validate="one_to_one"
    )
    changed_members = member_keys.merge(
        changed, on=["date", "code"], validate="one_to_one"
    )
    pd.testing.assert_series_equal(
        baseline_members["value"],
        changed_members["value"],
    )
    outsider_values = baseline.merge(
        context[["date", "code", PIT_MEMBERSHIP_COLUMN]],
        on=["date", "code"],
        validate="one_to_one",
    )
    assert outsider_values.loc[
        ~outsider_values[PIT_MEMBERSHIP_COLUMN], "value"
    ].isna().all()


def test_bab_requires_boolean_pit_context() -> None:
    prices = _prices()
    prices[PIT_MEMBERSHIP_COLUMN] = 1
    with pytest.raises(ValueError, match="必须是布尔列"):
        academic_bab(prices, {"window": 3})


@pytest.mark.parametrize(
    ("adapter", "parameters"),
    [
        (academic_high52w, {"window": 3}),
        (academic_illiq, {"window": 3}),
        (academic_retskew, {"window": 3}),
        (academic_strev, {"window": 3}),
        (vibe_long_term_reversal, {"window": 3}),
        (
            vibe_inverse_volume_growth,
            {"mean_window": 3, "change_lag": 3},
        ),
    ],
)
def test_all_cross_sectional_adapters_exclude_nonmembers(
    adapter,
    parameters: dict[str, int],
) -> None:
    prices = _prices(periods=12)
    context, _ = attach_pit_membership_context(prices, _membership(prices))
    baseline = adapter(context, parameters)

    corrupted = context.copy()
    outsider = corrupted["code"].eq("000004")
    corrupted.loc[outsider, "close"] *= np.linspace(
        1.0, 50.0, outsider.sum()
    )
    corrupted.loc[outsider, "volume"] *= np.linspace(
        1.0, 100.0, outsider.sum()
    )
    changed = adapter(corrupted, parameters)

    member_keys = context.loc[
        context[PIT_MEMBERSHIP_COLUMN], ["date", "code"]
    ]
    baseline_members = member_keys.merge(
        baseline, on=["date", "code"], validate="one_to_one"
    )
    changed_members = member_keys.merge(
        changed, on=["date", "code"], validate="one_to_one"
    )
    pd.testing.assert_series_equal(
        baseline_members["value"],
        changed_members["value"],
    )
    outsider_values = baseline.merge(
        context[["date", "code", PIT_MEMBERSHIP_COLUMN]],
        on=["date", "code"],
        validate="one_to_one",
    )
    assert outsider_values.loc[
        ~outsider_values[PIT_MEMBERSHIP_COLUMN], "value"
    ].isna().all()
