"""外部候选因子目录、适配器与隔离边界。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import time

import numpy as np
import pandas as pd
import pytest
import yaml

from quant.factors.external import (
    CANDIDATE_CATALOG_SCHEMA_VERSION,
    PIT_MEMBERSHIP_COLUMN,
    build_external_candidate_zoo,
    load_external_factor_catalog,
)
from quant.factors import build_default_alpha_zoo

CATALOG_PATH = Path("research/config/external_factors.yaml")
PINNED_VIBE_COMMIT = "c3b33d33836f02b8a1cadade992204b2236b15b4"
PINNED_QLIB_COMMIT = "d5379c520f66a39953bad76234a7019a72796fd0"
FACTOR_REFS = (
    "external_academic_bab@1.0.0",
    "external_academic_high52w@1.1.0",
    "external_academic_illiq@1.1.0",
    "external_academic_retskew@1.1.0",
    "external_academic_strev@1.1.0",
    "external_microsoft_qlib_kmid2@1.0.0",
    "external_microsoft_qlib_rsv20@1.0.0",
    "external_vibe_corr_rewire_stability@1.0.0",
    "external_vibe_inverse_volume_growth@1.0.0",
    "external_vibe_long_term_reversal@1.0.0",
)


def _candidate_prices(
    *,
    periods: int = 320,
    codes: int = 6,
) -> pd.DataFrame:
    dates = pd.bdate_range("2020-01-02", periods=periods)
    rows: list[dict[str, object]] = []
    for code_number in range(codes):
        code = f"{code_number + 1:06d}"
        trend = 0.0002 + code_number * 0.00015
        phase = code_number * 0.7
        for index, date in enumerate(dates):
            close = (
                10.0
                * (1.0 + trend) ** index
                * (1.0 + 0.025 * np.sin(index / 9.0 + phase))
            )
            volume = (
                1_000_000
                + code_number * 70_000
                + 80_000 * np.cos(index / 11.0 + phase)
            )
            rows.append(
                {
                    "date": date,
                    "code": code,
                    "open": float(
                        close
                        * (1.0 - 0.01 * np.sin(index / 5.0 + phase))
                    ),
                    "high": float(close * 1.03),
                    "low": float(close * 0.97),
                    "close": float(close),
                    "volume": float(volume),
                    PIT_MEMBERSHIP_COLUMN: True,
                }
            )
    return pd.DataFrame(rows)


def _wide(prices: pd.DataFrame, column: str) -> pd.DataFrame:
    return prices.pivot(index="date", columns="code", values=column)


def _wide_zscore(values: pd.DataFrame) -> pd.DataFrame:
    mean = values.mean(axis=1, skipna=True)
    std = values.std(axis=1, ddof=1, skipna=True)
    return values.sub(mean, axis=0).div(std.where(std > 0), axis=0)


def _long(values: pd.DataFrame, output_column: str) -> pd.DataFrame:
    result = (
        values.rename_axis(index="date", columns="code")
        .stack(future_stack=True)
        .rename(output_column)
        .reset_index()
    )
    return result.sort_values(["date", "code"]).reset_index(drop=True)


def _reference_outputs(prices: pd.DataFrame) -> dict[str, pd.DataFrame]:
    close = _wide(prices, "close")
    open_price = _wide(prices, "open")
    high = _wide(prices, "high")
    low = _wide(prices, "low")
    volume = _wide(prices, "volume")
    high52w = _wide_zscore(close / close.rolling(252, min_periods=252).max())
    daily_return = (close - close.shift(1)) / close.shift(1)
    market_return = daily_return.mean(axis=1, skipna=True)
    market_variance = market_return.rolling(
        252, min_periods=252
    ).var(ddof=1)
    market_covariance = daily_return.apply(
        lambda values: values.rolling(
            252, min_periods=252
        ).cov(market_return)
    )
    bab = _wide_zscore(
        -market_covariance.div(
            market_variance.where(market_variance > 0),
            axis=0,
        )
    )
    return_skew = daily_return.rolling(60, min_periods=60).skew()
    illiq_raw = (
        daily_return.abs()
        .div(close * volume)
        .rolling(21, min_periods=21)
        .mean()
    )
    short_return = (close - close.shift(21)) / close.shift(21)
    log_average_volume = np.log(
        volume.rolling(60, min_periods=60).mean() + 1.0
    )
    inverse_volume_growth = -(
        log_average_volume - log_average_volume.shift(60)
    )
    long_return = (close - close.shift(252)) / close.shift(252)
    kmid2 = (close - open_price) / (high - low + 1e-12)
    trailing_low = low.rolling(20, min_periods=20).min()
    trailing_high = high.rolling(20, min_periods=20).max()
    rsv20 = (close - trailing_low) / (
        trailing_high - trailing_low + 1e-12
    )
    return {
        "candidate_bab": _long(bab, "candidate_bab"),
        "candidate_high52w": _long(high52w, "candidate_high52w"),
        "candidate_illiq": _long(
            _wide_zscore(illiq_raw),
            "candidate_illiq",
        ),
        "candidate_retskew": _long(
            _wide_zscore(-return_skew),
            "candidate_retskew",
        ),
        "candidate_strev": _long(
            _wide_zscore(-short_return),
            "candidate_strev",
        ),
        "candidate_inverse_volume_growth": _long(
            _wide_zscore(inverse_volume_growth),
            "candidate_inverse_volume_growth",
        ),
        "candidate_long_term_reversal": _long(
            _wide_zscore(-long_return),
            "candidate_long_term_reversal",
        ),
        "candidate_microsoft_qlib_kmid2": _long(
            _wide_zscore(kmid2),
            "candidate_microsoft_qlib_kmid2",
        ),
        "candidate_microsoft_qlib_rsv20": _long(
            _wide_zscore(rsv20),
            "candidate_microsoft_qlib_rsv20",
        ),
    }


def test_catalog_pins_provenance_and_keeps_all_candidates_isolated() -> None:
    catalog = load_external_factor_catalog(CATALOG_PATH)

    assert catalog.factor_refs == FACTOR_REFS
    assert catalog.computable_factor_refs == FACTOR_REFS
    assert CANDIDATE_CATALOG_SCHEMA_VERSION == 4
    assert catalog.sources["vibe_trading"].commit == PINNED_VIBE_COMMIT
    assert catalog.sources["vibe_trading"].license == "MIT"
    assert (
        catalog.sources["vibe_trading"].license_blob_sha
        == "08701c0ee954c73edbc0d64178641cadd7faf58a"
    )
    assert len(catalog.sources["vibe_trading"].notice_sha256) == 64
    assert catalog.sources["microsoft_qlib"].commit == PINNED_QLIB_COMMIT
    assert catalog.sources["microsoft_qlib"].license == "MIT"
    assert (
        catalog.sources["microsoft_qlib"].license_blob_sha
        == "9e841e7a26e4eb057b24511e7b92d42b257a80e5"
    )
    assert {
        factor.lifecycle_status for factor in catalog.factors
    } == {"admission_evaluated"}
    bab_definition = catalog.selected(
        ["external_academic_bab@1.0.0"]
    )[0]
    assert bab_definition.lifecycle_status == "admission_evaluated"
    assert bab_definition.requires_pit is True
    assert "pit_universe_membership" in bab_definition.data_dependencies
    assert all(factor.requires_pit for factor in catalog.factors)
    assert all(
        factor.cross_sectional_context == "same_day_pit_membership"
        for factor in catalog.factors
    )
    assert all(not factor.allowed_in_strategy for factor in catalog.factors)
    assert {
        factor.hypothesis_mode for factor in catalog.factors
    } == {"retrospective"}
    assert all(len(factor.upstream_blob_sha) == 40 for factor in catalog.factors)
    corr_rewire = catalog.selected(
        ["external_vibe_corr_rewire_stability@1.0.0"]
    )[0]
    assert corr_rewire.adapter == "academic_corr_rewire"
    assert corr_rewire.lifecycle_status == "admission_evaluated"
    assert not corr_rewire.review_blockers
    assert len(corr_rewire.secondary_attributions) == 1
    attribution = corr_rewire.secondary_attributions[0]
    assert attribution.commit == "29e804ad713bb77b9ac934528ec061035b83b2e9"
    assert attribution.license == "Apache-2.0"
    assert (
        attribution.license_blob_sha
        == "261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64"
    )
    assert all(not factor.review_blockers for factor in catalog.factors)
    long_reversal = catalog.selected(
        ["external_vibe_long_term_reversal@1.0.0"]
    )[0]
    assert long_reversal.adapter == "vibe_long_term_reversal"
    assert long_reversal.proposed_adapter is None
    assert long_reversal.proposed_version is None
    assert long_reversal.lifecycle_status == "admission_evaluated"
    assert long_reversal.allowed_in_strategy is False

    assert catalog.snapshot() == load_external_factor_catalog(
        CATALOG_PATH
    ).snapshot()
    assert len(catalog.snapshot()["catalog_hash"]) == 64

    formal = build_default_alpha_zoo()
    candidate = catalog.build_zoo()
    assert formal.factor_refs == (
        "financial_value@1.0.0",
        "low_volatility@1.0.0",
        "momentum@1.0.0",
    )
    assert candidate.factor_refs == FACTOR_REFS
    assert set(formal.factor_refs).isdisjoint(candidate.factor_refs)


def test_catalog_fails_closed_on_strategy_authorization(
    tmp_path: Path,
) -> None:
    raw = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    invalid = deepcopy(raw)
    invalid["factors"][0]["allowed_in_strategy"] = True
    path = tmp_path / "external_factors.yaml"
    path.write_text(
        yaml.safe_dump(invalid, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="不得授权"):
        load_external_factor_catalog(path)

    invalid_context = deepcopy(raw)
    invalid_context["factors"][0]["requires_pit"] = False
    invalid_context_path = tmp_path / "invalid_context.yaml"
    invalid_context_path.write_text(
        yaml.safe_dump(
            invalid_context,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="requires_pit=true"):
        load_external_factor_catalog(invalid_context_path)

    invalid_blockers = deepcopy(raw)
    invalid_blockers["factors"][0]["review_blockers"] = [
        "performance_budget_unmet"
    ]
    invalid_blockers_path = tmp_path / "invalid_blockers.yaml"
    invalid_blockers_path.write_text(
        yaml.safe_dump(
            invalid_blockers,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="不得保留 review_blockers"):
        load_external_factor_catalog(invalid_blockers_path)


def test_catalog_requires_pinned_license_and_valid_secondary_attribution(
    tmp_path: Path,
) -> None:
    raw = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    missing_license = deepcopy(raw)
    del missing_license["sources"]["vibe_trading"]["license_blob_sha"]
    missing_path = tmp_path / "missing_license.yaml"
    missing_path.write_text(
        yaml.safe_dump(missing_license, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="license_blob_sha"):
        load_external_factor_catalog(missing_path)

    invalid_attribution = deepcopy(raw)
    invalid_attribution["factors"][0]["secondary_attributions"] = [
        {
            "name": "microsoft qlib",
            "repository": "https://github.com/microsoft/qlib",
            "commit": "d5379c520f66a39953bad76234a7019a72796fd0",
            "path": "qlib/contrib/data/handler.py",
            "blob_sha": "not-a-git-sha",
            "license": "MIT",
            "license_path": "LICENSE",
            "license_blob_sha": "9e841e7a26e4eb057b24511e7b92d42b257a80e5",
        }
    ]
    invalid_path = tmp_path / "invalid_attribution.yaml"
    invalid_path.write_text(
        yaml.safe_dump(
            invalid_attribution,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="blob_sha"):
        load_external_factor_catalog(invalid_path)


def test_candidate_adapters_match_pinned_upstream_formula_contract() -> None:
    prices = _candidate_prices()
    before = prices.copy(deep=True)
    zoo = build_external_candidate_zoo(CATALOG_PATH)
    references = _reference_outputs(prices)

    actual = zoo.compute_many(prices, FACTOR_REFS)

    for output_column, expected in references.items():
        pd.testing.assert_frame_equal(
            actual[["date", "code", output_column]],
            expected,
            check_exact=False,
            rtol=1e-12,
            atol=1e-12,
        )
    pd.testing.assert_frame_equal(prices, before)
    numeric = actual.drop(columns=["date", "code"]).to_numpy()
    assert not np.isinf(numeric).any()


def test_candidate_adapters_are_deterministic_and_causal() -> None:
    prices = _candidate_prices()
    zoo = build_external_candidate_zoo(CATALOG_PATH)
    baseline = zoo.compute_many(prices, FACTOR_REFS)

    probe = sorted(prices["date"].unique())[275]
    corrupted = prices.copy()
    future = corrupted["date"] > probe
    corrupted.loc[future, "close"] *= 17.0
    corrupted.loc[future, "volume"] *= 23.0
    changed = zoo.compute_many(corrupted, FACTOR_REFS)

    pd.testing.assert_frame_equal(
        baseline.loc[baseline["date"] <= probe].reset_index(drop=True),
        changed.loc[changed["date"] <= probe].reset_index(drop=True),
    )
    pd.testing.assert_frame_equal(
        baseline,
        zoo.compute_many(
            prices.sample(frac=1.0, random_state=9),
            FACTOR_REFS,
        ),
    )


def test_candidate_zoo_reuses_alpha_zoo_input_contract() -> None:
    prices = _candidate_prices(periods=40)
    zoo = build_external_candidate_zoo(
        CATALOG_PATH,
        ["external_academic_illiq@1.1.0"],
    )

    with pytest.raises(ValueError, match="缺少输入列"):
        zoo.compute(
            "external_academic_illiq@1.1.0",
            prices.drop(columns=["volume"]),
        )
    with pytest.raises(ValueError, match="重复 date\\+code"):
        zoo.compute(
            "external_academic_illiq@1.1.0",
            pd.concat([prices, prices.iloc[[0]]], ignore_index=True),
        )
    for factor_ref in FACTOR_REFS:
        with pytest.raises(ValueError, match="缺少输入列"):
            build_external_candidate_zoo(
                CATALOG_PATH,
                [factor_ref],
            ).compute(
                factor_ref,
                prices.drop(columns=[PIT_MEMBERSHIP_COLUMN]),
            )

    volume_ref = "external_vibe_inverse_volume_growth@1.0.0"
    with pytest.raises(ValueError, match="缺少输入列"):
        build_external_candidate_zoo(
            CATALOG_PATH,
            [volume_ref],
        ).compute(volume_ref, prices.drop(columns=["volume"]))


def test_inverse_volume_growth_uses_full_120_bar_warmup() -> None:
    prices = _candidate_prices(periods=125)
    factor_ref = "external_vibe_inverse_volume_growth@1.0.0"
    result = build_external_candidate_zoo(
        CATALOG_PATH,
        [factor_ref],
    ).compute(factor_ref, prices)
    dates = sorted(result["date"].unique())

    assert result.loc[
        result["date"].isin(dates[:119]),
        "candidate_inverse_volume_growth",
    ].isna().all()
    assert result.loc[
        result["date"].eq(dates[119]),
        "candidate_inverse_volume_growth",
    ].notna().all()


def test_candidate_batch_runtime_stays_vectorized() -> None:
    prices = _candidate_prices(periods=320, codes=100)
    zoo = build_external_candidate_zoo(CATALOG_PATH)

    started = time.perf_counter()
    result = zoo.compute_many(prices, FACTOR_REFS)
    elapsed = time.perf_counter() - started

    assert len(result) == len(prices)
    assert elapsed < 5.0
