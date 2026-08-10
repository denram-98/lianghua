"""corr_rewire 未注册原型的公式、PIT 与时间安全测试。"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from quant.factors.external import PIT_MEMBERSHIP_COLUMN
from quant.factors.external.corr_rewire import academic_corr_rewire

PARAMETERS = {
    "event_window": 4,
    "calm_window": 8,
    "min_coverage": 0.75,
    "min_peers": 2,
}


def _prices(periods: int = 35, codes: int = 6) -> pd.DataFrame:
    dates = pd.bdate_range("2024-01-02", periods=periods)
    rows = []
    for number in range(codes):
        code = f"{number + 1:06d}"
        for index, date in enumerate(dates):
            rows.append(
                {
                    "date": date,
                    "code": code,
                    "close": float(
                        10
                        + number
                        + index * (0.03 + number * 0.006)
                        + np.sin(index / 3.0 + number) * 0.25
                    ),
                    PIT_MEMBERSHIP_COLUMN: number < 5,
                }
            )
    return pd.DataFrame(rows)


def _window_corr(window: np.ndarray, min_obs: int) -> np.ndarray:
    observed = np.isfinite(window)
    count = observed.sum(axis=0)
    enough = count >= min_obs
    filled = np.where(observed, window, 0.0)
    mean = filled.sum(axis=0) / np.maximum(count, 1)
    centered = np.where(observed, window - mean, 0.0)
    norm = np.sqrt((centered * centered).sum(axis=0))
    scaled = centered / np.where(norm > 0, norm, np.nan)
    corr = scaled.T @ scaled
    corr[~enough, :] = np.nan
    corr[:, ~enough] = np.nan
    return corr


def _reference(prices: pd.DataFrame) -> pd.DataFrame:
    work = prices.sort_values(["date", "code"])
    close = work.pivot(index="date", columns="code", values="close")
    member = work.pivot(
        index="date",
        columns="code",
        values=PIT_MEMBERSHIP_COLUMN,
    ).astype(bool)
    returns = close.pct_change(fill_method=None).to_numpy(dtype=float)
    membership = member.to_numpy(dtype=bool)
    output = np.full_like(returns, np.nan)
    event_window = PARAMETERS["event_window"]
    calm_window = PARAMETERS["calm_window"]
    warmup = event_window + calm_window
    min_event = int(np.ceil(PARAMETERS["min_coverage"] * event_window))
    min_calm = int(np.ceil(PARAMETERS["min_coverage"] * calm_window))
    for index in range(warmup - 1, len(close)):
        active = np.flatnonzero(membership[index])
        event = returns[
            index - event_window + 1 : index + 1,
            :,
        ][:, active]
        calm = returns[
            index - warmup + 1 : index - event_window + 1,
            :,
        ][:, active]
        delta = np.abs(
            _window_corr(event, min_event)
            - _window_corr(calm, min_calm)
        )
        diagonal = np.arange(len(active))
        delta[diagonal, diagonal] = np.nan
        finite = np.isfinite(delta)
        counts = finite.sum(axis=1)
        raw = -(
            np.where(finite, delta, 0.0).sum(axis=1)
            / np.where(counts >= PARAMETERS["min_peers"], counts, np.nan)
        )
        std = np.nanstd(raw, ddof=1)
        if np.isfinite(std) and std > 0:
            output[index, active] = (raw - np.nanmean(raw)) / std
    wide = pd.DataFrame(output, index=close.index, columns=close.columns)
    return (
        wide.rename_axis(index="date", columns="code")
        .stack(future_stack=True)
        .rename("value")
        .reset_index()
        .sort_values(["date", "code"])
        .reset_index(drop=True)
    )


def test_prototype_matches_fixed_upstream_formula_with_missing_data() -> None:
    prices = _prices()
    prices.loc[
        prices["code"].eq("000002")
        & prices["date"].isin(sorted(prices["date"].unique())[14:16]),
        "close",
    ] = np.nan

    actual = academic_corr_rewire(prices, PARAMETERS)
    expected = _reference(prices)

    pd.testing.assert_frame_equal(
        actual,
        expected,
        check_exact=False,
        rtol=1e-10,
        atol=1e-10,
    )


def test_prototype_is_pit_isolated_deterministic_and_causal() -> None:
    prices = _prices()
    baseline = academic_corr_rewire(prices, PARAMETERS)
    corrupted = prices.copy()
    outsider = corrupted["code"].eq("000006")
    corrupted.loc[outsider, "close"] *= np.linspace(
        1.0, 100.0, outsider.sum()
    )
    changed = academic_corr_rewire(corrupted, PARAMETERS)
    pd.testing.assert_frame_equal(baseline, changed)
    assert baseline.loc[
        baseline["code"].eq("000006"), "value"
    ].isna().all()

    shuffled = academic_corr_rewire(
        prices.sample(frac=1.0, random_state=17),
        PARAMETERS,
    )
    pd.testing.assert_frame_equal(baseline, shuffled)

    probe = sorted(prices["date"].unique())[24]
    future_changed = prices.copy()
    future_changed.loc[future_changed["date"] > probe, "close"] *= 7.0
    causal = academic_corr_rewire(future_changed, PARAMETERS)
    pd.testing.assert_frame_equal(
        baseline.loc[baseline["date"] <= probe].reset_index(drop=True),
        causal.loc[causal["date"] <= probe].reset_index(drop=True),
    )


def test_corr_rewire_500_name_runtime_budget() -> None:
    prices = _prices(periods=320, codes=500)
    prices[PIT_MEMBERSHIP_COLUMN] = True
    parameters = {
        "event_window": 20,
        "calm_window": 120,
        "min_coverage": 0.9,
        "min_peers": 2,
    }

    started = time.perf_counter()
    result = academic_corr_rewire(prices, parameters)
    elapsed = time.perf_counter() - started

    assert result["value"].notna().sum() == (320 - 139) * 500
    assert elapsed < 8.0
