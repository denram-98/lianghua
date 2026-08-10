"""第八候选：诚实名名的长期价格反转拟适配器。"""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import shutil
import sys
import time

import numpy as np
import pandas as pd
import pytest
import yaml

from quant.factors.external import (
    ExternalFactorCatalog,
    canonical_sha256,
    evaluate_computable_activation_readiness,
    load_external_factor_catalog,
    verify_candidate_formula_fixture,
)
from quant.factors.external.adapters import vibe_long_term_reversal
from quant.research import load_hypothesis_registry
from research.pipeline import benchmark_candidate_adapter as benchmark_pipeline

CATALOG_PATH = Path("research/config/external_factors.yaml")
HYPOTHESES_PATH = Path("research/config/external_hypotheses.yaml")
CURRENT_REF = "external_vibe_long_term_reversal@1.0.0"
DRAFT_REF = "external_vibe_long_term_reversal@0.1.0"
PROPOSED_REF = CURRENT_REF
PARAMETERS_HASH = (
    "5906bafcd215904b374f4b0ce34d461eabad524fe876c88ee76f3a30b0d35d72"
)


def _prices(*, periods: int = 270, codes: int = 6) -> pd.DataFrame:
    dates = pd.bdate_range("2020-01-02", periods=periods)
    rows: list[dict[str, object]] = []
    for number in range(codes):
        for index, date in enumerate(dates):
            rows.append(
                {
                    "date": date,
                    "code": f"{number + 1:06d}",
                    "close": float(
                        (10.0 + number)
                        * (1.0 + 0.0003 * (number - 2)) ** index
                        * (1.0 + 0.02 * np.sin(index / 11 + number))
                    ),
                    "volume": float(1_000_000 + number * 10_000),
                    "candidate_pit_member": True,
                }
            )
    return pd.DataFrame(rows)


def _explicit_reference(
    prices: pd.DataFrame,
    *,
    window: int,
) -> pd.DataFrame:
    work = prices.sort_values(["code", "date"]).copy()
    previous = work.groupby("code")["close"].shift(window)
    raw = -((work["close"] - previous) / previous)
    raw = raw.where(work["candidate_pit_member"])
    grouped = raw.groupby(work["date"])
    mean = grouped.transform("mean")
    std = grouped.transform(lambda values: values.std(ddof=1))
    expected = work[["date", "code"]].copy()
    expected["value"] = (raw - mean) / std.where(std > 0)
    return expected


def test_proposed_adapter_matches_fixed_proxy_formula_and_missing_semantics() -> None:
    prices = _prices(periods=12)
    prices.loc[
        prices["code"].eq("000001") & prices["date"].eq(prices["date"].unique()[3]),
        "close",
    ] = np.nan

    actual = vibe_long_term_reversal(prices, {"window": 3})
    expected = _explicit_reference(prices, window=3)

    pd.testing.assert_frame_equal(actual, expected)
    affected_date = prices["date"].unique()[6]
    assert actual.loc[
        actual["date"].eq(affected_date)
        & actual["code"].eq("000001"),
        "value",
    ].isna().all()


def test_proposed_adapter_is_deterministic_causal_and_fast() -> None:
    prices = _prices(periods=270, codes=100)
    started = time.perf_counter()
    baseline = vibe_long_term_reversal(prices, {"window": 252})
    elapsed = time.perf_counter() - started
    shuffled = vibe_long_term_reversal(
        prices.sample(frac=1.0, random_state=20260802),
        {"window": 252},
    )
    pd.testing.assert_frame_equal(baseline, shuffled)

    probe = sorted(prices["date"].unique())[255]
    corrupted = prices.copy()
    corrupted.loc[corrupted["date"] > probe, "close"] *= 19.0
    changed = vibe_long_term_reversal(corrupted, {"window": 252})
    pd.testing.assert_frame_equal(
        baseline.loc[baseline["date"] <= probe].reset_index(drop=True),
        changed.loc[changed["date"] <= probe].reset_index(drop=True),
    )
    assert elapsed < 2.0


def test_real_catalog_candidate_is_evaluated_and_hypothesis_is_active() -> None:
    catalog = load_external_factor_catalog(CATALOG_PATH)
    factor = catalog.selected([CURRENT_REF])[0]
    hypotheses = load_hypothesis_registry(HYPOTHESES_PATH)
    definition = hypotheses.get("external_long_term_price_reversal@1.0.0")

    assert factor.lifecycle_status == "admission_evaluated"
    assert factor.adapter == "vibe_long_term_reversal"
    assert factor.proposed_adapter is None
    assert factor.proposed_version is None
    assert CURRENT_REF in catalog.computable_factor_refs
    assert definition.factor_bindings[0].factor_ref == PROPOSED_REF
    assert definition.factor_bindings[0].parameters_sha256 == PARAMETERS_HASH


def test_readiness_stays_unauthorized_even_when_technical_evidence_passes() -> None:
    catalog = load_external_factor_catalog(CATALOG_PATH)
    source = catalog.sources["vibe_trading"]
    activated = catalog.selected([CURRENT_REF])[0]
    draft = replace(
        activated,
        version="0.1.0",
        adapter=None,
        proposed_adapter="vibe_long_term_reversal",
        proposed_version="1.0.0",
        review_blockers=(
            "local_adapter_binding_pending",
            "computable_upgrade_requires_human_approval",
        ),
        lifecycle_status="imported",
    )
    draft_catalog = ExternalFactorCatalog(
        path=catalog.path,
        sources=catalog.sources,
        factors=(draft,),
    )
    pending = load_hypothesis_registry(HYPOTHESES_PATH)
    provenance = {
        "schema_version": 1,
        "catalog_hash": draft_catalog.snapshot()["catalog_hash"],
        "all_verified": True,
        "checks": [
            {
                "kind": "source",
                "name": source.source_id,
                "repository": source.repository,
                "commit": source.commit,
                "license_path": source.license_path,
                "license_blob_sha": source.license_blob_sha,
                "notice_path": source.notice_path,
                "notice_sha256": source.notice_sha256,
                "verified": True,
            }
        ],
        "auto_modify_strategy": False,
    }
    provenance["evidence_hash"] = canonical_sha256(provenance)
    performance = {
        "schema_version": 1,
        "current_factor_ref": DRAFT_REF,
        "passed": True,
        "subject": PROPOSED_REF,
        "adapter": "vibe_long_term_reversal",
        "parameters": {"window": 252},
        "parameters_sha256": PARAMETERS_HASH,
        "max_seconds": 5.0,
        "price_rows": 1000,
        "price_dates": 100,
        "price_codes": 10,
        "membership_rows": 800,
        "valid_membership_rows": 700,
        "context_sha256": "c" * 64,
        "output_sha256": "d" * 64,
        "auto_modify_strategy": False,
    }
    performance["evidence_hash"] = canonical_sha256(performance)
    performance["elapsed_seconds"] = 1.0
    performance["rows_per_second"] = 1000.0
    formula_prices = _prices(periods=270, codes=6)
    expected = _explicit_reference(formula_prices, window=252).rename(
        columns={"value": "expected_value"}
    )
    formula_fixture = formula_prices.merge(
        expected,
        on=["date", "code"],
        how="left",
        validate="one_to_one",
    )
    formula = verify_candidate_formula_fixture(
        formula_fixture,
        draft_catalog,
        factor_ref=DRAFT_REF,
    ).report

    readiness = evaluate_computable_activation_readiness(
        catalog=draft_catalog,
        factor_ref=DRAFT_REF,
        provenance_report=provenance,
        formula_report=formula,
        performance_report=performance,
        pending_hypotheses=pending,
    )

    assert readiness["technical_ready"] is True
    assert readiness["issues"] == []
    assert readiness["formula_evidence_hash"] == formula["evidence_hash"]
    assert readiness["human_approval_required"] is True
    assert readiness["activation_authorized"] is False
    assert readiness["auto_activate"] is False
    assert readiness["auto_modify_strategy"] is False


def test_generic_performance_pipeline_supports_imported_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prices = _prices(periods=270, codes=6)
    membership = prices[["date", "code"]].copy()
    output = tmp_path / "performance.json"
    config = tmp_path / "research" / "config"
    config.mkdir(parents=True)
    shutil.copytree(
        "research/config/notices",
        config / "notices",
    )
    raw_catalog = yaml.safe_load(
        CATALOG_PATH.read_text(encoding="utf-8")
    )
    row = next(
        item
        for item in raw_catalog["factors"]
        if item["factor_id"] == "external_vibe_long_term_reversal"
    )
    row.update(
        {
            "version": "0.1.0",
            "adapter": None,
            "proposed_adapter": "vibe_long_term_reversal",
            "proposed_version": "1.0.0",
            "review_blockers": [
                "local_adapter_binding_pending",
                "computable_upgrade_requires_human_approval",
            ],
            "lifecycle_status": "imported",
        }
    )
    catalog_path = config / "external_factors.yaml"
    catalog_path.write_text(
        yaml.safe_dump(
            raw_catalog,
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(benchmark_pipeline, "load_experiment", lambda: {})
    monkeypatch.setattr(
        benchmark_pipeline,
        "load_prices",
        lambda **_: prices.drop(columns=["candidate_pit_member"]),
    )
    monkeypatch.setattr(
        benchmark_pipeline,
        "build_tradable_universe",
        lambda frame: frame,
    )
    monkeypatch.setattr(
        benchmark_pipeline,
        "load_candidate_membership",
        lambda _: membership,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark_candidate_adapter.py",
            "--factor-ref",
            DRAFT_REF,
            "--catalog",
            str(catalog_path),
            "--max-seconds",
            "5",
            "--output",
            str(output),
        ],
    )

    benchmark_pipeline.main()

    first = json.loads(output.read_text(encoding="utf-8"))
    benchmark_pipeline.main()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["current_factor_ref"] == DRAFT_REF
    assert report["subject"] == PROPOSED_REF
    assert report["adapter"] == "vibe_long_term_reversal"
    assert report["parameters_sha256"] == PARAMETERS_HASH
    assert report["passed"] is True
    assert report["valid_membership_rows"] > 0
    assert report["auto_modify_strategy"] is False
    assert report["evidence_hash"] == first["evidence_hash"]
    assert report["output_sha256"] == first["output_sha256"]
