"""用冻结输入/期望值夹具验证外部候选本地公式适配器。"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import time
from typing import Any

import numpy as np
import pandas as pd

from .adapters import ADAPTERS
from .catalog import ExternalFactorCatalog
from .evidence import canonical_sha256


FORMULA_VERIFICATION_SCHEMA_VERSION = 1
EXPECTED_COLUMN = "expected_value"


def _frame_sha256(frame: pd.DataFrame) -> str:
    normalized = frame.copy()
    normalized["date"] = pd.to_datetime(
        normalized["date"], errors="raise"
    ).dt.normalize()
    normalized["code"] = normalized["code"].astype(str)
    normalized = normalized.sort_values(["date", "code"]).reset_index(
        drop=True
    )
    schema = "|".join(
        f"{column}:{normalized[column].dtype}"
        for column in normalized.columns
    ).encode("utf-8")
    values = pd.util.hash_pandas_object(
        normalized,
        index=False,
    ).values.tobytes()
    return hashlib.sha256(schema + b"\0" + values).hexdigest()


def _same_frame(left: pd.DataFrame, right: pd.DataFrame) -> bool:
    try:
        pd.testing.assert_frame_equal(
            left.reset_index(drop=True),
            right.reset_index(drop=True),
            check_exact=False,
            rtol=1e-12,
            atol=1e-12,
        )
    except AssertionError:
        return False
    return True


@dataclass(frozen=True)
class FormulaVerification:
    """公式夹具验证结果。"""

    report: dict[str, Any]
    actual: pd.DataFrame

    @property
    def passed(self) -> bool:
        return bool(self.report["passed"])


def verify_candidate_formula_fixture(
    fixture: pd.DataFrame,
    catalog: ExternalFactorCatalog,
    *,
    factor_ref: str,
    rtol: float = 1e-10,
    atol: float = 1e-12,
) -> FormulaVerification:
    """比较白名单适配器与独立冻结期望值，不执行任何上游代码。"""
    if rtol < 0 or atol < 0:
        raise ValueError("rtol/atol 不能为负数")
    factor = catalog.selected([factor_ref])[0]
    adapter_name = factor.adapter or factor.proposed_adapter
    if adapter_name is None:
        raise ValueError("候选没有已绑定或拟绑定适配器")
    try:
        adapter = ADAPTERS[adapter_name]
    except KeyError:
        raise ValueError(f"候选适配器未进入白名单: {adapter_name}") from None
    required = {"date", "code", EXPECTED_COLUMN, *factor.required_columns}
    missing = sorted(required - set(fixture.columns))
    if missing:
        raise ValueError("公式夹具缺少列: " + ", ".join(missing))
    if fixture.empty:
        raise ValueError("公式夹具不能为空")

    work = fixture.copy()
    work["date"] = pd.to_datetime(work["date"], errors="raise").dt.normalize()
    work["code"] = work["code"].astype(str)
    if work.duplicated(["date", "code"]).any():
        raise ValueError("公式夹具存在重复 date+code")
    work = work.sort_values(["date", "code"]).reset_index(drop=True)
    calculation = work.drop(columns=[EXPECTED_COLUMN])
    expected = work[["date", "code", EXPECTED_COLUMN]].rename(
        columns={EXPECTED_COLUMN: "value"}
    )

    started = time.perf_counter()
    actual = adapter(calculation, factor.parameters)
    compute_seconds = time.perf_counter() - started
    repeated = adapter(
        calculation.sample(frac=1.0, random_state=20260729),
        factor.parameters,
    )
    required_output = ["date", "code", "value"]
    if list(actual.columns) != required_output:
        raise ValueError("候选适配器必须返回 date/code/value")
    if list(repeated.columns) != required_output:
        raise ValueError("候选适配器重复计算返回结构不一致")
    for frame in (actual, repeated):
        frame["date"] = pd.to_datetime(
            frame["date"], errors="raise"
        ).dt.normalize()
        frame["code"] = frame["code"].astype(str)
        if frame.duplicated(["date", "code"]).any():
            raise ValueError("候选适配器输出存在重复 date+code")
        frame.sort_values(["date", "code"], inplace=True)
        frame.reset_index(drop=True, inplace=True)

    issues: list[str] = []
    expected_keys = expected[["date", "code"]].reset_index(drop=True)
    actual_keys = actual[["date", "code"]].reset_index(drop=True)
    keys_match = expected_keys.equals(actual_keys)
    if not keys_match:
        issues.append("formula_fixture_keys_mismatch")
    deterministic = _same_frame(actual, repeated)
    if not deterministic:
        issues.append("formula_adapter_not_deterministic")

    nan_mismatch_count = 0
    infinite_mismatch_count = 0
    close_count = 0
    max_abs_error: float | None = None
    if keys_match:
        expected_values = expected["value"].to_numpy(dtype=float)
        actual_values = actual["value"].to_numpy(dtype=float)
        expected_nan = np.isnan(expected_values)
        actual_nan = np.isnan(actual_values)
        nan_mismatch_count = int(np.count_nonzero(expected_nan != actual_nan))
        if nan_mismatch_count:
            issues.append("formula_fixture_nan_semantics_mismatch")
        expected_inf = np.isinf(expected_values)
        actual_inf = np.isinf(actual_values)
        infinite_mismatch_count = int(
            np.count_nonzero(
                (expected_inf != actual_inf)
                | (
                    expected_inf
                    & actual_inf
                    & (np.signbit(expected_values) != np.signbit(actual_values))
                )
            )
        )
        if infinite_mismatch_count:
            issues.append("formula_fixture_infinite_semantics_mismatch")
        finite = np.isfinite(expected_values) & np.isfinite(actual_values)
        close = np.isclose(
            expected_values[finite],
            actual_values[finite],
            rtol=rtol,
            atol=atol,
            equal_nan=True,
        )
        close_count = int(np.count_nonzero(close))
        if close.size and not bool(close.all()):
            issues.append("formula_fixture_values_mismatch")
        if finite.any():
            max_abs_error = float(
                np.max(
                    np.abs(
                        expected_values[finite] - actual_values[finite]
                    )
                )
            )

    subject = (
        factor.factor_ref
        if factor.adapter is not None
        else f"{factor.factor_id}@{factor.proposed_version}"
    )
    evidence: dict[str, Any] = {
        "schema_version": FORMULA_VERIFICATION_SCHEMA_VERSION,
        "current_factor_ref": factor.factor_ref,
        "subject": subject,
        "adapter": adapter_name,
        "parameters": dict(factor.parameters),
        "parameters_sha256": canonical_sha256(dict(factor.parameters)),
        "candidate_definition_hash": factor.metadata()[
            "candidate_definition_hash"
        ],
        "upstream_path": factor.upstream_path,
        "upstream_blob_sha": factor.upstream_blob_sha,
        "fixture_sha256": _frame_sha256(work),
        "expected_output_sha256": _frame_sha256(expected),
        "actual_output_sha256": _frame_sha256(actual),
        "fixture_rows": int(len(work)),
        "keys_match": keys_match,
        "deterministic": deterministic,
        "nan_mismatch_count": nan_mismatch_count,
        "infinite_mismatch_count": infinite_mismatch_count,
        "finite_comparison_count": int(close_count),
        "max_abs_error": max_abs_error,
        "rtol": float(rtol),
        "atol": float(atol),
        "passed": not issues,
        "issues": issues,
        "upstream_code_executed": False,
        "auto_activate": False,
        "auto_modify_strategy": False,
    }
    evidence["evidence_hash"] = canonical_sha256(evidence)
    return FormulaVerification(
        report={**evidence, "compute_seconds": compute_seconds},
        actual=actual,
    )


__all__ = [
    "EXPECTED_COLUMN",
    "FORMULA_VERIFICATION_SCHEMA_VERSION",
    "FormulaVerification",
    "verify_candidate_formula_fixture",
]
