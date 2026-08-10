"""无收益标签的外部候选预筛选。"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from quant.factors.external.screening import (
    CandidateScreenPolicy,
    screen_external_candidates,
)


def _values() -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(72)
    dates = pd.bdate_range("2024-01-02", periods=80)
    codes = [f"{index:06d}" for index in range(25)]
    rows = []
    for date in dates:
        base = rng.normal(size=len(codes))
        for code, value in zip(codes, base):
            rows.append(
                {
                    "date": date,
                    "code": code,
                    "candidate_good": value,
                    "candidate_duplicate": value,
                    "candidate_constant": 1.0,
                }
            )
    metadata = pd.DataFrame(
        [
            {
                "factor_ref": "external_good@1.0.0",
                "output_column": "candidate_good",
            },
            {
                "factor_ref": "external_duplicate@1.0.0",
                "output_column": "candidate_duplicate",
            },
            {
                "factor_ref": "external_constant@1.0.0",
                "output_column": "candidate_constant",
            },
        ]
    )
    return pd.DataFrame(rows), metadata


def test_screening_checks_signal_health_without_auto_promotion(
    tmp_path,
) -> None:
    values, metadata = _values()
    policy = CandidateScreenPolicy(
        min_valid_days=60,
        min_cross_section=20,
    )

    result = screen_external_candidates(
        values,
        factor_metadata=metadata,
        policy=policy,
        catalog_hash="a" * 64,
        validation_evidence_hash="b" * 64,
    )

    states = result.factors.set_index("output_column")["state"].to_dict()
    assert states["candidate_good"] == "screened_in"
    assert states["candidate_duplicate"] == "screened_in"
    assert states["candidate_constant"] == "screened_out"
    pair = result.pairs[
        result.pairs["left_output_column"].eq("candidate_good")
        & result.pairs["right_output_column"].eq("candidate_duplicate")
    ].iloc[0]
    assert pair["classification"] == "overlap_review"
    assert not bool(pair["auto_drop"])
    report = result.report()
    assert report["auto_promote"] is False
    assert report["formal_strategy_modified"] is False
    assert len(report["evidence_hash"]) == 64

    paths = result.write(tmp_path)
    assert all(path.is_file() for path in paths)
    written = json.loads(
        (tmp_path / "candidate_screen_report.json").read_text("utf-8")
    )
    assert written["evidence_hash"] == report["evidence_hash"]


def test_screening_preserves_authoritative_coverage_denominator() -> None:
    values, metadata = _values()
    missing = values["code"].astype(int) < 10
    values.loc[missing, "candidate_good"] = np.nan

    result = screen_external_candidates(
        values,
        factor_metadata=metadata.iloc[[0]],
        policy=CandidateScreenPolicy(
            min_post_warmup_coverage=0.90,
            min_valid_days=60,
            min_cross_section=10,
        ),
        catalog_hash="a" * 64,
        validation_evidence_hash="b" * 64,
    )
    row = result.factors.iloc[0]

    assert row["post_warmup_coverage"] == 0.60
    assert row["state"] == "screened_out"
    assert "min_post_warmup_coverage" in row["gates_failed"]
