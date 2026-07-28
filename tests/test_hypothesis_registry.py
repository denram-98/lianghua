"""假设注册表：不可变定义、精确因子绑定与 Bench 证据派生。"""
from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pandas as pd
import pytest

from quant.factors import build_default_alpha_zoo
from quant.research import (
    FactorBinding,
    HypothesisDefinition,
    HypothesisRegistry,
    NegationCondition,
    load_hypothesis_registry,
)


MOMENTUM_HASH = (
    "bbc5c6ecc09d42b24625d06f0e660f5077916c8e6394071bbdbedc2bcf180bf1"
)


def _definition(
    *,
    version: str = "1.0.0",
    registration_mode: str = "prospective",
    parameters_sha256: str = MOMENTUM_HASH,
    threshold: float = 0.0,
    registered_at: str = "2023-12-01T00:00:00+08:00",
) -> HypothesisDefinition:
    binding = FactorBinding(
        factor_ref="momentum@1.0.0",
        parameters_sha256=parameters_sha256,
        role="primary",
    )
    return HypothesisDefinition(
        hypothesis_id="momentum_persistence",
        version=version,
        title="中期动量持续性",
        statement="中期动量在固定样本外具有正向五日 Rank IC。",
        rationale="投资者反应不足可能带来价格延续。",
        registration_mode=registration_mode,
        registered_at=registered_at,
        universe="csi500",
        horizon_days=5,
        factor_bindings=(binding,),
        negation_conditions=(
            NegationCondition(
                condition_id="non_positive_oos_ic",
                factor_ref=binding.factor_ref,
                parameters_sha256=binding.parameters_sha256,
                metric="oos_ic_mean",
                operator="lte",
                threshold=threshold,
                description="固定样本外平均 IC 不为正。",
            ),
        ),
    )


def _summary(*, state: str, oos_ic_mean: float) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "factor": "mom",
                "state": state,
                "oos_ic_mean": oos_ic_mean,
                "median_fold_ic": oos_ic_mean,
            }
        ]
    )


def test_definition_identity_is_versioned_immutable_and_hashed() -> None:
    definition = _definition()

    assert definition.hypothesis_ref == "momentum_persistence@1.0.0"
    assert len(definition.definition_sha256) == 64
    with pytest.raises(FrozenInstanceError):
        definition.factor_bindings[0].parameters_sha256 = "a" * 64
    with pytest.raises(ValueError, match="SemVer"):
        _definition(version="v1")


def test_registry_rejects_duplicate_and_stale_factor_instance() -> None:
    zoo = build_default_alpha_zoo()
    registry = HypothesisRegistry([_definition()])

    with pytest.raises(ValueError, match="重复假设"):
        registry.register(_definition())
    registry.register(_definition(version="2.0.0"))
    registry.validate_factor_instances(zoo)

    stale = HypothesisRegistry(
        [_definition(parameters_sha256="a" * 64)]
    )
    with pytest.raises(ValueError, match="参数哈希"):
        stale.validate_factor_instances(zoo)


def test_formal_factor_coverage_fails_closed() -> None:
    zoo = build_default_alpha_zoo()
    registry = HypothesisRegistry([_definition()])
    formal = {
        "momentum@1.0.0": zoo.parameter_hash("momentum@1.0.0"),
        "low_volatility@1.0.0": zoo.parameter_hash(
            "low_volatility@1.0.0"
        ),
    }

    with pytest.raises(ValueError, match="未登记假设"):
        registry.require_coverage(formal)


def test_prospective_registration_must_precede_fixed_oos() -> None:
    late = _definition(registered_at="2024-02-01T00:00:00+08:00")

    with pytest.raises(ValueError, match="晚于固定 OOS"):
        HypothesisRegistry([late]).validate_protocol(
            fixed_oos_start="2024-01-01"
        )

    retrospective = _definition(
        registration_mode="retrospective", registered_at="2026-07-26T00:00:00+08:00"
    )
    HypothesisRegistry([retrospective]).validate_protocol(
        fixed_oos_start="2024-01-01"
    )


@pytest.mark.parametrize(
    ("state", "ic", "expected"),
    [
        ("admitted", 0.03, "supported"),
        ("rejected", -0.01, "falsified"),
        ("rejected", 0.01, "not_supported"),
        ("insufficient_data", 0.03, "inconclusive"),
        ("invalid", 0.03, "invalid"),
    ],
)
def test_outcome_is_derived_from_bench_evidence(
    state: str,
    ic: float,
    expected: str,
) -> None:
    registry = HypothesisRegistry([_definition()])

    snapshot = registry.snapshot_from_bench(
        summary=_summary(state=state, oos_ic_mean=ic),
        factor_bindings={"mom": "momentum@1.0.0"},
        factor_parameter_hashes={"momentum@1.0.0": MOMENTUM_HASH},
        run_id="bench-run",
        fixed_oos_start="2024-01-01",
        fixed_oos_end="2024-12-31",
        policy_sha256="a" * 64,
        report_sha256="b" * 64,
    )

    assert snapshot["hypotheses"][0]["outcome"] == expected


def test_retrospective_definition_never_claims_independent_support() -> None:
    registry = HypothesisRegistry(
        [_definition(registration_mode="retrospective")]
    )

    snapshot = registry.snapshot_from_bench(
        summary=_summary(state="admitted", oos_ic_mean=0.03),
        factor_bindings={"mom": "momentum@1.0.0"},
        factor_parameter_hashes={"momentum@1.0.0": MOMENTUM_HASH},
        run_id="bench-run",
        fixed_oos_start="2024-01-01",
        fixed_oos_end="2024-12-31",
        policy_sha256="a" * 64,
        report_sha256="b" * 64,
    )

    row = snapshot["hypotheses"][0]
    assert row["outcome"] == "retrospective"
    assert row["counterfactual_outcome"] == "supported"


def test_missing_metric_fails_closed() -> None:
    registry = HypothesisRegistry([_definition()])
    summary = _summary(state="admitted", oos_ic_mean=0.03).drop(
        columns=["oos_ic_mean"]
    )

    with pytest.raises(ValueError, match="缺少否定条件指标"):
        registry.snapshot_from_bench(
            summary=summary,
            factor_bindings={"mom": "momentum@1.0.0"},
            factor_parameter_hashes={
                "momentum@1.0.0": MOMENTUM_HASH
            },
            run_id="bench-run",
            fixed_oos_start="2024-01-01",
            fixed_oos_end="2024-12-31",
            policy_sha256="a" * 64,
            report_sha256="b" * 64,
        )


def test_yaml_loading_and_snapshot_are_reproducible(tmp_path) -> None:
    source = tmp_path / "hypotheses.yaml"
    source.write_text(
        f"""
schema_version: 1
hypotheses:
  - hypothesis_id: momentum_persistence
    version: 1.0.0
    title: 中期动量持续性
    statement: 中期动量在固定样本外具有正向五日 Rank IC。
    rationale: 投资者反应不足可能带来价格延续。
    registration_mode: retrospective
    registered_at: "2026-07-26T00:00:00+08:00"
    universe: csi500
    horizon_days: 5
    factor_bindings:
      - factor_ref: momentum@1.0.0
        parameters_sha256: {MOMENTUM_HASH}
        role: primary
    negation_conditions:
      - condition_id: non_positive_oos_ic
        factor_ref: momentum@1.0.0
        parameters_sha256: {MOMENTUM_HASH}
        metric: oos_ic_mean
        operator: lte
        threshold: 0.0
        description: 固定样本外平均 IC 不为正。
""".strip(),
        encoding="utf-8",
    )
    registry = load_hypothesis_registry(source)

    first = registry.snapshot()
    second = registry.snapshot()
    target = registry.write_snapshot(tmp_path / "registry.json")

    assert first == second
    assert len(first["registry_sha256"]) == 64
    assert json.loads(target.read_text("utf-8")) == first


def test_project_registry_covers_current_formal_factor_instances() -> None:
    zoo = build_default_alpha_zoo()
    registry = load_hypothesis_registry(
        Path("research/config/hypotheses.yaml")
    )
    instances = {
        reference: zoo.parameter_hash(reference)
        for reference in zoo.factor_refs
    }

    registry.validate_factor_instances(zoo)
    registry.validate_protocol(fixed_oos_start="2024-01-01")
    registry.require_coverage(instances)
    assert len(registry.hypothesis_refs) == 3
    assert {
        registry.get(reference).registration_mode
        for reference in registry.hypothesis_refs
    } == {"retrospective"}
