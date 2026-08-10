"""外部候选因子校验证据。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from quant.factors.external import load_external_factor_catalog
from quant.factors.external.validation import (
    validate_external_candidates,
    write_external_candidate_validation,
)

CATALOG_PATH = Path("research/config/external_factors.yaml")


def _prices() -> pd.DataFrame:
    dates = pd.bdate_range("2019-01-02", periods=310)
    rows = []
    for number in range(5):
        code = f"{number + 1:06d}"
        for index, date in enumerate(dates):
            close = (
                8.0
                + number
                + index * (0.008 + number * 0.001)
                + np.sin(index / (7.0 + number)) * 0.3
            )
            open_price = close * (
                1.0 + 0.002 * np.cos(index / 5.0 + number)
            )
            rows.append(
                {
                    "date": date,
                    "code": code,
                    "open": open_price,
                    "high": max(open_price, close) * 1.02,
                    "low": min(open_price, close) * 0.98,
                    "close": close,
                    "volume": 900_000 + number * 50_000 + index * 20,
                    "candidate_pit_member": True,
                }
            )
    return pd.DataFrame(rows)


def test_validation_report_is_causal_reproducible_and_non_promoting(
    tmp_path: Path,
) -> None:
    prices = _prices()
    catalog = load_external_factor_catalog(CATALOG_PATH)

    first, inventory, values = validate_external_candidates(prices, catalog)
    second, _, _ = validate_external_candidates(prices, catalog)

    assert first["status"] == "validated"
    assert first["deterministic"] is True
    assert first["causal_sentinel"] is True
    assert first["formal_strategy_modified"] is False
    assert first["auto_promote"] is False
    assert first["evidence_hash"] == second["evidence_hash"]
    assert first["data_sha256"] == second["data_sha256"]
    assert len(first["metrics"]) == len(catalog.computable_factor_refs)
    assert set(inventory["factor_ref"]) == set(
        catalog.computable_factor_refs
    )
    assert set(inventory["lifecycle_status"]) == {"admission_evaluated"}
    assert "external_vibe_corr_rewire_stability@1.0.0" in set(
        inventory["factor_ref"]
    )

    paths = write_external_candidate_validation(
        tmp_path,
        report=first,
        inventory=inventory,
        values=values,
    )
    assert all(path.is_file() for path in paths)


def test_validation_uses_full_history_before_pit_eligibility_filter() -> None:
    prices = _prices()
    catalog = load_external_factor_catalog(CATALOG_PATH)
    eligible_dates = pd.DatetimeIndex(
        sorted(prices["date"].unique())[-5:]
    )
    eligible_pairs = prices.loc[
        prices["date"].isin(eligible_dates),
        ["date", "code"],
    ]

    report, _, values = validate_external_candidates(
        prices,
        catalog,
        eligible_pairs=eligible_pairs,
    )

    assert report["output_rows"] == len(eligible_pairs)
    assert report["eligibility_sha256"] is not None
    assert values["date"].min() == eligible_dates.min()
    first_day = values[values["date"] == eligible_dates.min()]
    assert first_day["candidate_high52w"].notna().all()
