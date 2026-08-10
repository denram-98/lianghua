"""冻结公式期望值必须逐行约束本地适配器及缺失语义。"""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

from quant.factors.external import (
    load_external_factor_catalog,
    verify_candidate_formula_fixture,
)
from research.pipeline import verify_candidate_formula as formula_pipeline


FACTOR_REF = "external_vibe_long_term_reversal@1.0.0"


def _fixture() -> pd.DataFrame:
    dates = pd.bdate_range("2020-01-02", periods=260)
    rows: list[dict[str, object]] = []
    for number in range(6):
        for index, date in enumerate(dates):
            rows.append(
                {
                    "date": date,
                    "code": f"{number + 1:06d}",
                    "close": float(
                        (10 + number)
                        * (1 + 0.0002 * (number - 2)) ** index
                        * (1 + 0.01 * np.sin(index / 9 + number))
                    ),
                    "candidate_pit_member": not (
                        number == 0 and index >= 257
                    ),
                }
            )
    work = pd.DataFrame(rows).sort_values(["code", "date"])
    previous = work.groupby("code")["close"].shift(252)
    raw = -((work["close"] - previous) / previous)
    raw = raw.where(work["candidate_pit_member"])
    grouped = raw.groupby(work["date"])
    mean = grouped.transform("mean")
    std = grouped.transform(lambda values: values.std(ddof=1))
    work["expected_value"] = (raw - mean) / std.where(std > 0)
    return work.reset_index(drop=True)


def test_formula_fixture_passes_and_freezes_expected_and_actual_hashes() -> None:
    catalog = load_external_factor_catalog(
        "research/config/external_factors.yaml"
    )

    result = verify_candidate_formula_fixture(
        _fixture().sample(frac=1.0, random_state=7),
        catalog,
        factor_ref=FACTOR_REF,
    )

    assert result.passed is True
    assert result.report["issues"] == []
    assert result.report["keys_match"] is True
    assert result.report["deterministic"] is True
    assert result.report["nan_mismatch_count"] == 0
    assert result.report["infinite_mismatch_count"] == 0
    assert len(result.report["fixture_sha256"]) == 64
    assert len(result.report["expected_output_sha256"]) == 64
    assert len(result.report["actual_output_sha256"]) == 64
    assert result.report["upstream_code_executed"] is False
    assert result.report["auto_modify_strategy"] is False


def test_formula_fixture_detects_value_and_nan_semantics_drift() -> None:
    catalog = load_external_factor_catalog(
        "research/config/external_factors.yaml"
    )
    wrong_value = _fixture()
    finite_index = wrong_value["expected_value"].first_valid_index()
    assert finite_index is not None
    wrong_value.loc[finite_index, "expected_value"] += 0.5
    value_result = verify_candidate_formula_fixture(
        wrong_value,
        catalog,
        factor_ref=FACTOR_REF,
    )

    wrong_nan = _fixture()
    nan_index = wrong_nan["expected_value"].isna().idxmax()
    wrong_nan.loc[nan_index, "expected_value"] = 0.0
    nan_result = verify_candidate_formula_fixture(
        wrong_nan,
        catalog,
        factor_ref=FACTOR_REF,
    )

    assert value_result.passed is False
    assert "formula_fixture_values_mismatch" in value_result.report["issues"]
    assert nan_result.passed is False
    assert "formula_fixture_nan_semantics_mismatch" in (
        nan_result.report["issues"]
    )


def test_formula_verify_cli_writes_immutable_non_promoting_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture_path = tmp_path / "formula_fixture.csv"
    output_path = tmp_path / "formula_report.json"
    _fixture().to_csv(fixture_path, index=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "verify_candidate_formula.py",
            "--factor-ref",
            FACTOR_REF,
            "--fixture",
            str(fixture_path),
            "--output",
            str(output_path),
        ],
    )

    formula_pipeline.main()
    first = json.loads(output_path.read_text(encoding="utf-8"))
    formula_pipeline.main()
    repeated = json.loads(output_path.read_text(encoding="utf-8"))

    assert first == repeated
    assert first["passed"] is True
    assert first["auto_activate"] is False
    assert first["auto_modify_strategy"] is False
