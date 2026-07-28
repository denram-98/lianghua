"""候选因子库：注册、版本、计算合同与 Alpha Bench 分类。"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.data import clean_prices
from quant.factors import (
    AlphaZoo,
    FactorAdmissionRecord,
    FactorDefinition,
    build_default_alpha_zoo,
    cross_section_zscore,
    financial_value,
    industry_neutral,
    momentum,
    volatility_quality,
)
from quant.strategies import MultiFactorStrategy


def _identity_factor(
    prices: pd.DataFrame,
    parameters: dict,
) -> pd.DataFrame:
    return prices[["date", "code"]].assign(value=float(parameters["value"]))


def _shrinking_factor(
    prices: pd.DataFrame,
    parameters: dict,
) -> pd.DataFrame:
    del parameters
    return prices.iloc[:-1][["date", "code"]].assign(value=1.0)


def _extra_column_factor(
    prices: pd.DataFrame,
    parameters: dict,
) -> pd.DataFrame:
    del parameters
    return prices[["date", "code"]].assign(value=1.0, extra="bad")


def _nonnumeric_factor(
    prices: pd.DataFrame,
    parameters: dict,
) -> pd.DataFrame:
    del parameters
    return prices[["date", "code"]].assign(value="not-a-number")


def _definition(
    *,
    factor_id: str = "demo",
    version: str = "1.0.0",
    output_column: str | None = None,
    calculator=_identity_factor,
) -> FactorDefinition:
    return FactorDefinition(
        factor_id=factor_id,
        version=version,
        output_column=output_column or factor_id,
        display_name="演示因子",
        description="用于验证 Alpha Zoo Interface 的测试因子。",
        family="test",
        direction="higher_is_better",
        required_columns=("close",),
        data_dependencies=("daily_price",),
        parameters={"value": 2.0},
        calculator=calculator,
    )


def test_default_zoo_registers_only_existing_formal_factors() -> None:
    zoo = build_default_alpha_zoo(
        value_financial_weights={"roe": 0.6, "roa": 0.4},
        financial_fallback_to_proxy=False,
        financial_min_metrics_per_stock=2,
    )

    assert zoo.factor_refs == (
        "financial_value@1.0.0",
        "low_volatility@1.0.0",
        "momentum@1.0.0",
    )
    metadata = zoo.metadata_frame().set_index("factor_ref")
    assert metadata.loc["momentum@1.0.0", "output_column"] == "mom"
    assert metadata.loc["momentum@1.0.0", "family"] == "momentum"
    assert metadata.loc[
        "financial_value@1.0.0", "requires_pit"
    ] == pytest.approx(True)
    assert metadata.loc[
        "financial_value@1.0.0", "default_parameters"
    ]["metric_weights"] == {
        "roe": 0.6,
        "roa": 0.4,
    }
    assert metadata["definition_hash"].str.fullmatch(r"[0-9a-f]{64}").all()


def test_default_zoo_rejects_untrustworthy_financial_contracts() -> None:
    with pytest.raises(ValueError, match="禁止 fallback_to_proxy"):
        build_default_alpha_zoo(financial_fallback_to_proxy=True)
    with pytest.raises(ValueError, match="正权重财务指标"):
        build_default_alpha_zoo(
            value_financial_weights={"roe": 0.0, "roa": 0.0}
        )
    with pytest.raises(ValueError, match="必须为正整数"):
        build_default_alpha_zoo(financial_min_metrics_per_stock=0)


def test_registration_rejects_duplicate_id_and_invalid_version() -> None:
    zoo = AlphaZoo([_definition()])

    with pytest.raises(ValueError, match="重复因子"):
        zoo.register(_definition())
    zoo.register(_definition(version="2.0.0"))
    assert zoo.factor_refs == ("demo@1.0.0", "demo@2.0.0")
    with pytest.raises(ValueError, match="version"):
        _definition(version="v1")


def test_compute_preserves_authoritative_date_code_matrix(mock_prices) -> None:
    prices = clean_prices(mock_prices)
    zoo = AlphaZoo([_definition()])

    result = zoo.compute("demo@1.0.0", prices)

    assert list(result.columns) == ["date", "code", "demo"]
    assert len(result) == len(prices)
    assert not result.duplicated(["date", "code"]).any()
    assert result["demo"].eq(2.0).all()
    assert result[["date", "code"]].reset_index(drop=True).equals(
        prices.sort_values(["date", "code"])[["date", "code"]].reset_index(
            drop=True
        )
    )


def test_compute_fails_closed_on_missing_inputs_duplicates_or_shrinkage(
    mock_prices,
) -> None:
    prices = clean_prices(mock_prices)
    zoo = AlphaZoo([_definition()])

    with pytest.raises(ValueError, match="缺少输入列"):
        zoo.compute("demo@1.0.0", prices.drop(columns=["close"]))
    with pytest.raises(ValueError, match="重复 date\\+code"):
        zoo.compute(
            "demo@1.0.0",
            pd.concat([prices, prices.iloc[[0]]]),
        )

    shrinking = AlphaZoo([_definition(calculator=_shrinking_factor)])
    with pytest.raises(ValueError, match="静默缩小"):
        shrinking.compute("demo@1.0.0", prices)


def test_compute_rejects_extra_or_nonnumeric_output(mock_prices) -> None:
    prices = clean_prices(mock_prices)
    extra = AlphaZoo([_definition(calculator=_extra_column_factor)])
    nonnumeric = AlphaZoo([_definition(calculator=_nonnumeric_factor)])

    with pytest.raises(ValueError, match="只能包含"):
        extra.compute("demo@1.0.0", prices)
    with pytest.raises(ValueError, match="非数值"):
        nonnumeric.compute("demo@1.0.0", prices)


def test_compute_many_uses_registered_postprocessing(mock_prices) -> None:
    prices = clean_prices(mock_prices)
    zoo = build_default_alpha_zoo()

    result = zoo.compute_many(
        prices,
        ["momentum@1.0.0", "low_volatility@1.0.0"],
    )

    assert list(result.columns) == ["date", "code", "mom", "low_vol"]
    assert len(result) == len(prices)
    assert result[["date", "code"]].equals(
        prices.sort_values(["date", "code"])[["date", "code"]].reset_index(
            drop=True
        )
    )


def test_compute_many_rejects_output_alias_collision(mock_prices) -> None:
    prices = clean_prices(mock_prices)
    zoo = AlphaZoo(
        [
            _definition(factor_id="first", output_column="same"),
            _definition(factor_id="second", output_column="same"),
        ]
    )

    with pytest.raises(ValueError, match="output_column 冲突"):
        zoo.compute_many(
            prices,
            ["first@1.0.0", "second@1.0.0"],
        )


def _manual_processed_factor(
    prices: pd.DataFrame,
    raw: pd.DataFrame,
    output_column: str,
) -> pd.DataFrame:
    exposure = prices[["date", "code", "industry"]]
    result = raw.merge(
        exposure,
        on=["date", "code"],
        how="left",
        validate="one_to_one",
    ).rename(columns={"value": output_column})
    result = industry_neutral(result, output_column)
    result = cross_section_zscore(result, output_column)
    return result.sort_values(["date", "code"])[
        ["date", "code", output_column]
    ].reset_index(drop=True)


def test_default_adapters_match_current_formal_factor_pipeline(
    mock_prices,
) -> None:
    prices = clean_prices(mock_prices)
    prices["industry"] = "同一行业"
    prices["financial_ann_date"] = prices["date"] - pd.Timedelta(days=1)
    code_rank = prices["code"].rank(method="dense").astype(float)
    prices["roe"] = code_rank
    prices["net_margin"] = code_rank * 0.8
    prices["roa"] = code_rank * 0.6
    prices["profit_yoy"] = code_rank * 0.4
    prices["revenue_yoy"] = code_rank * 0.2
    before = prices.copy(deep=True)
    zoo = build_default_alpha_zoo()

    actual = zoo.compute_many(
        prices,
        [
            "momentum@1.0.0",
            "low_volatility@1.0.0",
            "financial_value@1.0.0",
        ],
    )
    expected = _manual_processed_factor(
        prices,
        momentum(prices, lookback=120, skip=20),
        "mom",
    )
    expected = expected.merge(
        _manual_processed_factor(
            prices,
            volatility_quality(prices, lookback=60),
            "low_vol",
        ),
        on=["date", "code"],
        validate="one_to_one",
    )
    expected = expected.merge(
        _manual_processed_factor(prices, financial_value(prices), "value"),
        on=["date", "code"],
        validate="one_to_one",
    )

    pd.testing.assert_frame_equal(actual, expected)
    formal = MultiFactorStrategy(
        factor_weights={"mom": 0.4, "low_vol": 0.4, "value": 0.2},
        financial_fallback_to_proxy=False,
        financial_min_metrics_per_stock=3,
        require_complete_factor=True,
    )._build_composite(prices)
    formal = formal.sort_values(["date", "code"])[
        ["date", "code", "mom", "low_vol", "value"]
    ].reset_index(drop=True)
    pd.testing.assert_frame_equal(actual, formal)
    pd.testing.assert_frame_equal(prices, before)


def test_parameter_hash_is_canonical() -> None:
    zoo = build_default_alpha_zoo()
    first = {
        "metric_weights": {"roe": 0.6, "roa": 0.4},
        "min_metrics_per_stock": 2,
        "fallback_to_proxy": False,
    }
    second = {
        "fallback_to_proxy": False,
        "min_metrics_per_stock": 2,
        "metric_weights": {"roa": 0.4, "roe": 0.6},
    }

    assert zoo.parameter_hash("financial_value@1.0.0", first) == (
        zoo.parameter_hash("financial_value@1.0.0", second)
    )


def _admission(
    zoo: AlphaZoo,
    factor_ref: str,
    state: str,
) -> FactorAdmissionRecord:
    definition = zoo.get(factor_ref)
    return FactorAdmissionRecord(
        factor_ref=factor_ref,
        output_column=definition.output_column,
        parameters_sha256=zoo.parameter_hash(factor_ref),
        state=state,
        bench_run_id="20260726T000000Z-research-demo",
        policy_sha256="a" * 64,
        report_sha256="b" * 64,
    )


def test_bench_aliases_project_to_exact_factor_instances() -> None:
    zoo = build_default_alpha_zoo()
    summary = pd.DataFrame(
        {
            "factor": ["mom", "low_vol", "value"],
            "state": ["admitted", "rejected", "invalid"],
        }
    )

    records = zoo.admission_records(
        summary,
        bench_run_id="bench-run",
        policy_sha256="a" * 64,
        report_sha256="b" * 64,
    )

    assert [record.factor_ref for record in records] == [
        "momentum@1.0.0",
        "low_volatility@1.0.0",
        "financial_value@1.0.0",
    ]
    assert records[0].parameters_sha256 == zoo.parameter_hash(
        "momentum@1.0.0"
    )
    with pytest.raises(ValueError, match="未注册因子别名"):
        zoo.admission_records(
            pd.DataFrame({"factor": ["score"], "state": ["admitted"]}),
            bench_run_id="bench-run",
            policy_sha256="a" * 64,
            report_sha256="b" * 64,
        )


def test_snapshot_projects_versioned_admission_evidence_reproducibly(
    tmp_path,
) -> None:
    zoo = build_default_alpha_zoo()
    admissions = [
        _admission(zoo, "momentum@1.0.0", "admitted"),
        _admission(zoo, "low_volatility@1.0.0", "rejected"),
        _admission(zoo, "financial_value@1.0.0", "invalid"),
    ]

    first = zoo.snapshot(admissions=admissions)
    second = zoo.snapshot(admissions=admissions)
    path = zoo.write_snapshot(
        tmp_path / "alpha_zoo_snapshot.json",
        admissions=admissions,
    )

    assert first == second
    assert first["schema_version"] == 1
    assert len(first["zoo_hash"]) == 64
    states = {
        row["factor_ref"]: row["classification"] for row in first["factors"]
    }
    assert states == {
        "momentum@1.0.0": "admitted",
        "low_volatility@1.0.0": "rejected",
        "financial_value@1.0.0": "invalid",
    }
    assert json.loads(path.read_text("utf-8")) == first

    unknown = FactorAdmissionRecord(
        factor_ref="unknown@1.0.0",
        output_column="unknown",
        parameters_sha256="c" * 64,
        state="admitted",
        bench_run_id="run",
        policy_sha256="a" * 64,
        report_sha256="b" * 64,
    )
    with pytest.raises(KeyError, match="未注册因子"):
        zoo.snapshot(admissions=[unknown])
    with pytest.raises(ValueError, match="state"):
        _admission(zoo, "momentum@1.0.0", "watch")


def test_multi_version_bench_requires_explicit_binding() -> None:
    zoo = AlphaZoo(
        [
            _definition(version="1.0.0"),
            _definition(version="2.0.0"),
        ]
    )
    summary = pd.DataFrame(
        {"factor": ["demo"], "state": ["admitted"]}
    )
    evidence = {
        "bench_run_id": "bench-run",
        "policy_sha256": "a" * 64,
        "report_sha256": "b" * 64,
    }

    with pytest.raises(ValueError, match="必须显式选择"):
        zoo.admission_records(summary, **evidence)

    records = zoo.admission_records(
        summary,
        factor_bindings={"demo": "demo@2.0.0"},
        **evidence,
    )

    assert len(records) == 1
    assert records[0].factor_ref == "demo@2.0.0"
    assert records[0].parameters_sha256 == zoo.parameter_hash(
        "demo@2.0.0"
    )


def test_new_version_does_not_inherit_old_admission() -> None:
    zoo = AlphaZoo(
        [
            _definition(version="1.0.0"),
            _definition(version="2.0.0"),
        ]
    )

    snapshot = zoo.snapshot(
        admissions=[_admission(zoo, "demo@1.0.0", "admitted")]
    )
    states = {
        row["factor_ref"]: row["classification"]
        for row in snapshot["factors"]
    }

    assert states["demo@1.0.0"] == "admitted"
    assert states["demo@2.0.0"] == "candidate"
