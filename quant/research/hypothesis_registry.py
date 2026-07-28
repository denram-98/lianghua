"""假设注册表：把假设、因子实例、实验、结果与否定条件连成证据链。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np
import pandas as pd
import yaml


HYPOTHESIS_REGISTRY_SCHEMA_VERSION = 1
REGISTRATION_MODES = ("prospective", "retrospective")
HYPOTHESIS_OUTCOMES = (
    "untested",
    "supported",
    "falsified",
    "not_supported",
    "inconclusive",
    "invalid",
    "retrospective",
)
NEGATION_OPERATORS = ("eq", "neq", "gt", "gte", "lt", "lte")

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_BENCH_STATES = ("admitted", "rejected", "insufficient_data", "invalid")


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(child) for key, child in value.items()}
    if isinstance(value, tuple):
        return [_thaw(child) for child in value]
    if isinstance(value, np.generic):
        return _thaw(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _thaw(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _require_identifier(value: str, *, field: str) -> str:
    result = str(value).strip()
    if not _ID_PATTERN.fullmatch(result):
        raise ValueError(f"{field} 必须是 lower_snake_case")
    return result


def _require_sha256(value: str, *, field: str) -> str:
    result = str(value)
    if not _SHA256_PATTERN.fullmatch(result):
        raise ValueError(f"{field} 必须是 SHA-256")
    return result


def _require_factor_ref(value: str) -> str:
    result = str(value)
    factor_id, separator, version = result.rpartition("@")
    if (
        not separator
        or not _ID_PATTERN.fullmatch(factor_id)
        or not _VERSION_PATTERN.fullmatch(version)
    ):
        raise ValueError("factor_ref 必须包含 lower_snake_case@SemVer")
    return result


def _parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("registered_at 必须是 ISO-8601 时间") from exc
    if parsed.tzinfo is None:
        raise ValueError("registered_at 必须包含时区")
    return parsed


@dataclass(frozen=True)
class FactorBinding:
    """假设绑定的确切因子实例，而不是可变输出别名。"""

    factor_ref: str
    parameters_sha256: str
    role: str = "primary"

    def __post_init__(self) -> None:
        object.__setattr__(self, "factor_ref", _require_factor_ref(self.factor_ref))
        object.__setattr__(
            self,
            "parameters_sha256",
            _require_sha256(
                self.parameters_sha256, field="parameters_sha256"
            ),
        )
        object.__setattr__(
            self, "role", _require_identifier(self.role, field="role")
        )

    @property
    def instance_id(self) -> str:
        return f"{self.factor_ref}#{self.parameters_sha256}"

    def to_dict(self) -> dict[str, str]:
        return {
            "factor_ref": self.factor_ref,
            "parameters_sha256": self.parameters_sha256,
            "role": self.role,
            "instance_id": self.instance_id,
        }


@dataclass(frozen=True)
class NegationCondition:
    """预先声明、可机读的反证条件。"""

    condition_id: str
    factor_ref: str
    parameters_sha256: str
    metric: str
    operator: str
    threshold: float | int | str | bool
    description: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "condition_id",
            _require_identifier(self.condition_id, field="condition_id"),
        )
        object.__setattr__(self, "factor_ref", _require_factor_ref(self.factor_ref))
        object.__setattr__(
            self,
            "parameters_sha256",
            _require_sha256(
                self.parameters_sha256, field="parameters_sha256"
            ),
        )
        object.__setattr__(
            self, "metric", _require_identifier(self.metric, field="metric")
        )
        if self.operator not in NEGATION_OPERATORS:
            raise ValueError(f"operator 必须属于 {NEGATION_OPERATORS}")
        if isinstance(self.threshold, float) and not math.isfinite(
            self.threshold
        ):
            raise ValueError("threshold 必须是有限值")
        if not str(self.description).strip():
            raise ValueError("description 不能为空")

    @property
    def instance_id(self) -> str:
        return f"{self.factor_ref}#{self.parameters_sha256}"

    def evaluate(self, value: Any) -> bool:
        if value is None or pd.isna(value):
            raise ValueError(
                f"否定条件 {self.condition_id} 的指标不可求值"
            )
        operations = {
            "eq": lambda left, right: left == right,
            "neq": lambda left, right: left != right,
            "gt": lambda left, right: left > right,
            "gte": lambda left, right: left >= right,
            "lt": lambda left, right: left < right,
            "lte": lambda left, right: left <= right,
        }
        try:
            return bool(operations[self.operator](value, self.threshold))
        except TypeError as exc:
            raise ValueError(
                f"否定条件 {self.condition_id} 指标类型不兼容"
            ) from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "condition_id": self.condition_id,
            "factor_ref": self.factor_ref,
            "parameters_sha256": self.parameters_sha256,
            "metric": self.metric,
            "operator": self.operator,
            "threshold": self.threshold,
            "description": self.description,
        }


@dataclass(frozen=True)
class HypothesisDefinition:
    """一个不可变、可版本化的研究假设。"""

    hypothesis_id: str
    version: str
    title: str
    statement: str
    rationale: str
    registration_mode: str
    registered_at: str
    universe: str
    horizon_days: int
    factor_bindings: tuple[FactorBinding, ...]
    negation_conditions: tuple[NegationCondition, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "hypothesis_id",
            _require_identifier(self.hypothesis_id, field="hypothesis_id"),
        )
        if not _VERSION_PATTERN.fullmatch(str(self.version)):
            raise ValueError("version 必须是 SemVer")
        for field in ("title", "statement", "rationale", "universe"):
            if not str(getattr(self, field)).strip():
                raise ValueError(f"{field} 不能为空")
        if self.registration_mode not in REGISTRATION_MODES:
            raise ValueError(
                f"registration_mode 必须属于 {REGISTRATION_MODES}"
            )
        _parse_timestamp(self.registered_at)
        if int(self.horizon_days) <= 0:
            raise ValueError("horizon_days 必须为正整数")
        bindings = tuple(self.factor_bindings)
        conditions = tuple(self.negation_conditions)
        if not bindings:
            raise ValueError("factor_bindings 不能为空")
        if not conditions:
            raise ValueError("negation_conditions 不能为空")
        if any(not isinstance(item, FactorBinding) for item in bindings):
            raise TypeError("factor_bindings 只能包含 FactorBinding")
        if any(
            not isinstance(item, NegationCondition) for item in conditions
        ):
            raise TypeError(
                "negation_conditions 只能包含 NegationCondition"
            )
        instance_ids = [item.instance_id for item in bindings]
        if len(instance_ids) != len(set(instance_ids)):
            raise ValueError("factor_bindings 存在重复因子实例")
        condition_ids = [item.condition_id for item in conditions]
        if len(condition_ids) != len(set(condition_ids)):
            raise ValueError("negation_conditions 存在重复 condition_id")
        unknown = sorted(
            {
                condition.instance_id
                for condition in conditions
                if condition.instance_id not in instance_ids
            }
        )
        if unknown:
            raise ValueError(
                "否定条件未绑定到假设因子实例: " + ", ".join(unknown)
            )
        object.__setattr__(self, "factor_bindings", bindings)
        object.__setattr__(self, "negation_conditions", conditions)

    @property
    def hypothesis_ref(self) -> str:
        return f"{self.hypothesis_id}@{self.version}"

    def metadata(self) -> dict[str, Any]:
        return {
            "hypothesis_ref": self.hypothesis_ref,
            "hypothesis_id": self.hypothesis_id,
            "version": self.version,
            "title": self.title,
            "statement": self.statement,
            "rationale": self.rationale,
            "registration_mode": self.registration_mode,
            "registered_at": self.registered_at,
            "universe": self.universe,
            "horizon_days": int(self.horizon_days),
            "factor_bindings": [
                item.to_dict() for item in self.factor_bindings
            ],
            "negation_conditions": [
                item.to_dict() for item in self.negation_conditions
            ],
        }

    @property
    def definition_sha256(self) -> str:
        return _sha256(self.metadata())


class HypothesisRegistry:
    """假设可信关系的深 Module；不修改因子、策略或风险限制。"""

    def __init__(
        self, definitions: Iterable[HypothesisDefinition] = ()
    ) -> None:
        self._definitions: dict[str, HypothesisDefinition] = {}
        for definition in definitions:
            self.register(definition)

    @property
    def hypothesis_refs(self) -> tuple[str, ...]:
        return tuple(sorted(self._definitions))

    def register(self, definition: HypothesisDefinition) -> None:
        if not isinstance(definition, HypothesisDefinition):
            raise TypeError("只能注册 HypothesisDefinition")
        if definition.hypothesis_ref in self._definitions:
            raise ValueError(f"重复假设: {definition.hypothesis_ref}")
        self._definitions[definition.hypothesis_ref] = definition

    def get(self, hypothesis_ref: str) -> HypothesisDefinition:
        reference = str(hypothesis_ref)
        if "@" not in reference:
            raise KeyError("hypothesis_ref 必须显式包含 @version")
        try:
            return self._definitions[reference]
        except KeyError:
            raise KeyError(f"未注册假设: {reference}") from None

    def validate_factor_instances(self, zoo: Any) -> None:
        for definition in self._definitions.values():
            for binding in definition.factor_bindings:
                zoo.get(binding.factor_ref)
                actual = zoo.parameter_hash(binding.factor_ref)
                if binding.parameters_sha256 != actual:
                    raise ValueError(
                        f"{binding.factor_ref} 参数哈希与假设绑定不一致"
                    )

    def validate_protocol(self, *, fixed_oos_start: str | date) -> None:
        oos_date = pd.Timestamp(fixed_oos_start).date()
        for definition in self._definitions.values():
            if (
                definition.registration_mode == "prospective"
                and _parse_timestamp(definition.registered_at).date()
                >= oos_date
            ):
                raise ValueError(
                    f"{definition.hypothesis_ref} 登记时间晚于固定 OOS 起点"
                )

    def require_coverage(
        self, formal_factor_instances: Mapping[str, str]
    ) -> None:
        registered = {
            binding.instance_id
            for definition in self._definitions.values()
            for binding in definition.factor_bindings
        }
        missing = sorted(
            f"{factor_ref}#{parameters_sha256}"
            for factor_ref, parameters_sha256 in formal_factor_instances.items()
            if f"{factor_ref}#{parameters_sha256}" not in registered
        )
        if missing:
            raise ValueError("正式因子实例未登记假设: " + ", ".join(missing))

    def snapshot(self) -> dict[str, Any]:
        rows = [
            {
                **self._definitions[reference].metadata(),
                "definition_sha256": self._definitions[
                    reference
                ].definition_sha256,
                "outcome": "untested",
            }
            for reference in self.hypothesis_refs
        ]
        payload = {
            "schema_version": HYPOTHESIS_REGISTRY_SCHEMA_VERSION,
            "hypotheses": rows,
        }
        payload["registry_sha256"] = _sha256(payload)
        return payload

    def snapshot_from_bench(
        self,
        *,
        summary: pd.DataFrame,
        factor_bindings: Mapping[str, str],
        factor_parameter_hashes: Mapping[str, str],
        run_id: str,
        fixed_oos_start: str,
        fixed_oos_end: str,
        policy_sha256: str,
        report_sha256: str,
    ) -> dict[str, Any]:
        if not str(run_id).strip():
            raise ValueError("run_id 不能为空")
        _require_sha256(policy_sha256, field="policy_sha256")
        _require_sha256(report_sha256, field="report_sha256")
        required = {"factor", "state"}
        missing_columns = sorted(required - set(summary.columns))
        if missing_columns:
            raise ValueError(
                "Alpha Bench summary 缺少列: " + ", ".join(missing_columns)
            )
        if summary["factor"].duplicated().any():
            raise ValueError("Alpha Bench summary 存在重复 factor")
        evidence: dict[str, dict[str, Any]] = {}
        for row in summary.to_dict(orient="records"):
            alias = str(row["factor"])
            if alias not in factor_bindings:
                continue
            factor_ref = _require_factor_ref(factor_bindings[alias])
            if factor_ref not in factor_parameter_hashes:
                raise ValueError(f"{factor_ref} 缺少实际参数哈希")
            parameters_sha256 = _require_sha256(
                factor_parameter_hashes[factor_ref],
                field="parameters_sha256",
            )
            state = str(row["state"])
            if state not in _BENCH_STATES:
                raise ValueError(f"未知 Alpha Bench state: {state}")
            metrics = {
                str(key): _thaw(value)
                for key, value in row.items()
                if key not in {"factor", "state"}
            }
            evidence[f"{factor_ref}#{parameters_sha256}"] = {
                "factor_ref": factor_ref,
                "parameters_sha256": parameters_sha256,
                "output_column": alias,
                "bench_state": state,
                "metrics": metrics,
            }

        rows: list[dict[str, Any]] = []
        for reference in self.hypothesis_refs:
            definition = self._definitions[reference]
            factor_evidence: list[dict[str, Any]] = []
            for binding in definition.factor_bindings:
                if binding.instance_id not in evidence:
                    raise ValueError(
                        f"{reference} 缺少因子实验结果: {binding.instance_id}"
                    )
                factor_evidence.append(evidence[binding.instance_id])
            condition_results: list[dict[str, Any]] = []
            states = {
                item["bench_state"] for item in factor_evidence
            }
            if "invalid" in states:
                derived = "invalid"
            elif "insufficient_data" in states:
                derived = "inconclusive"
            else:
                by_instance = {
                    f"{item['factor_ref']}#{item['parameters_sha256']}": item
                    for item in factor_evidence
                }
                for condition in definition.negation_conditions:
                    metrics = by_instance[condition.instance_id]["metrics"]
                    if condition.metric not in metrics:
                        raise ValueError(
                            f"{reference} 缺少否定条件指标: "
                            f"{condition.metric}"
                        )
                    matched = condition.evaluate(metrics[condition.metric])
                    condition_results.append(
                        {
                            **condition.to_dict(),
                            "observed": metrics[condition.metric],
                            "matched": matched,
                        }
                    )
                if any(item["matched"] for item in condition_results):
                    derived = "falsified"
                elif states == {"admitted"}:
                    derived = "supported"
                else:
                    derived = "not_supported"
            row = {
                **definition.metadata(),
                "definition_sha256": definition.definition_sha256,
                "outcome": derived,
                "experiment": {
                    "run_id": run_id,
                    "fixed_oos_start": fixed_oos_start,
                    "fixed_oos_end": fixed_oos_end,
                    "policy_sha256": policy_sha256,
                    "report_sha256": report_sha256,
                    "factor_evidence": factor_evidence,
                    "condition_evaluations": condition_results,
                },
            }
            if definition.registration_mode == "retrospective":
                row["counterfactual_outcome"] = derived
                row["outcome"] = "retrospective"
            rows.append(row)
        payload = {
            "schema_version": HYPOTHESIS_REGISTRY_SCHEMA_VERSION,
            "hypotheses": rows,
        }
        payload["registry_sha256"] = _sha256(payload)
        return payload

    def write_snapshot(
        self,
        path: str | Path,
        *,
        snapshot: Mapping[str, Any] | None = None,
    ) -> Path:
        payload = dict(snapshot or self.snapshot())
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, raw = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        temporary = Path(raw)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(
                    payload,
                    stream,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    allow_nan=False,
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return target


def load_hypothesis_registry(path: str | Path) -> HypothesisRegistry:
    """从 YAML Adapter 加载领域定义；业务校验仍在 Module 内。"""
    source = Path(path)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError("假设注册表配置必须是映射")
    if payload.get("schema_version") != HYPOTHESIS_REGISTRY_SCHEMA_VERSION:
        raise ValueError("不支持的假设注册表 schema_version")
    raw_definitions = payload.get("hypotheses")
    if not isinstance(raw_definitions, list) or not raw_definitions:
        raise ValueError("hypotheses 必须是非空列表")
    definitions: list[HypothesisDefinition] = []
    for raw in raw_definitions:
        if not isinstance(raw, Mapping):
            raise ValueError("hypothesis 定义必须是映射")
        bindings = tuple(
            FactorBinding(**dict(item))
            for item in raw.get("factor_bindings", ())
        )
        conditions = tuple(
            NegationCondition(**dict(item))
            for item in raw.get("negation_conditions", ())
        )
        fields = {
            key: value
            for key, value in raw.items()
            if key not in {"factor_bindings", "negation_conditions"}
        }
        definitions.append(
            HypothesisDefinition(
                **fields,
                factor_bindings=bindings,
                negation_conditions=conditions,
            )
        )
    return HypothesisRegistry(definitions)


__all__ = [
    "HYPOTHESIS_OUTCOMES",
    "HYPOTHESIS_REGISTRY_SCHEMA_VERSION",
    "NEGATION_OPERATORS",
    "REGISTRATION_MODES",
    "FactorBinding",
    "HypothesisDefinition",
    "HypothesisRegistry",
    "NegationCondition",
    "load_hypothesis_registry",
]
