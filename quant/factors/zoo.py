"""Alpha Zoo：版本化因子注册、计算合同与准入证据投影。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np
import pandas as pd

from .momentum import momentum
from .neutralize import cross_section_zscore, industry_neutral
from .quality import volatility_quality
from .value import DEFAULT_VALUE_FINANCIAL_WEIGHTS, financial_value


ALPHA_ZOO_SCHEMA_VERSION = 1
FACTOR_ADMISSION_STATES = (
    "admitted",
    "rejected",
    "insufficient_data",
    "invalid",
)
FACTOR_DIRECTIONS = ("higher_is_better", "lower_is_better")

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

FactorCalculator = Callable[
    [pd.DataFrame, Mapping[str, Any]],
    pd.DataFrame,
]


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): _freeze_json(child)
                for key, child in sorted(value.items(), key=lambda item: str(item[0]))
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(child) for child in value)
    if isinstance(value, np.generic):
        return _freeze_json(value.item())
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError(
        "因子参数必须是 JSON 可序列化值，"
        f"收到 {type(value).__name__}"
    )


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _thaw_json(child)
            for key, child in value.items()
        }
    if isinstance(value, tuple):
        return [_thaw_json(child) for child in value]
    return value


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _thaw_json(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate_identifier(value: str, *, name: str) -> str:
    result = str(value).strip()
    if not _ID_PATTERN.fullmatch(result):
        raise ValueError(f"{name} 必须是 lower_snake_case: {value!r}")
    return result


@dataclass(frozen=True)
class FactorDefinition:
    """一个不可变、可版本化的候选因子定义。"""

    factor_id: str
    version: str
    output_column: str
    display_name: str
    description: str
    family: str
    direction: str
    required_columns: tuple[str, ...]
    data_dependencies: tuple[str, ...]
    parameters: Mapping[str, Any]
    calculator: FactorCalculator
    required_any_columns: tuple[str, ...] = ()
    min_required_any: int = 0
    requires_pit: bool = False
    neutralize_by: str | None = None
    standardize: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "factor_id",
            _validate_identifier(self.factor_id, name="factor_id"),
        )
        if not _VERSION_PATTERN.fullmatch(str(self.version)):
            raise ValueError(
                "version 必须是 MAJOR.MINOR.PATCH: "
                f"{self.version!r}"
            )
        object.__setattr__(
            self,
            "output_column",
            _validate_identifier(self.output_column, name="output_column"),
        )
        for name in ("display_name", "description", "family"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} 不能为空")
        if self.direction not in FACTOR_DIRECTIONS:
            raise ValueError(
                f"direction 必须属于 {FACTOR_DIRECTIONS}: "
                f"{self.direction!r}"
            )
        required = tuple(dict.fromkeys(map(str, self.required_columns)))
        required_any = tuple(
            dict.fromkeys(map(str, self.required_any_columns))
        )
        dependencies = tuple(
            dict.fromkeys(map(str, self.data_dependencies))
        )
        if any(not value.strip() for value in (*required, *required_any)):
            raise ValueError("required columns 不能为空")
        if int(self.min_required_any) < 0:
            raise ValueError("min_required_any 不能为负数")
        if int(self.min_required_any) > len(required_any):
            raise ValueError(
                "min_required_any 不能大于 required_any_columns 数量"
            )
        if self.neutralize_by and self.neutralize_by not in required:
            raise ValueError(
                "neutralize_by 必须同时列入 required_columns"
            )
        if not callable(self.calculator):
            raise TypeError("calculator 必须可调用")
        object.__setattr__(self, "required_columns", required)
        object.__setattr__(
            self,
            "required_any_columns",
            required_any,
        )
        object.__setattr__(self, "data_dependencies", dependencies)
        object.__setattr__(
            self,
            "parameters",
            _freeze_json(dict(self.parameters)),
        )

    @property
    def factor_ref(self) -> str:
        return f"{self.factor_id}@{self.version}"

    @property
    def implementation_ref(self) -> str:
        return (
            f"{self.calculator.__module__}:"
            f"{self.calculator.__qualname__}"
        )

    @property
    def transform_chain(self) -> tuple[str, ...]:
        transforms: list[str] = []
        if self.neutralize_by:
            transforms.append(f"industry_neutral:{self.neutralize_by}")
        if self.standardize:
            transforms.append("cross_section_zscore")
        return tuple(transforms)

    def metadata(self) -> dict[str, Any]:
        metadata = {
            "factor_ref": self.factor_ref,
            "factor_id": self.factor_id,
            "version": self.version,
            "output_column": self.output_column,
            "display_name": self.display_name,
            "description": self.description,
            "family": self.family,
            "direction": self.direction,
            "required_columns": list(self.required_columns),
            "required_any_columns": list(self.required_any_columns),
            "min_required_any": int(self.min_required_any),
            "data_dependencies": list(self.data_dependencies),
            "requires_pit": bool(self.requires_pit),
            "default_parameters": _thaw_json(self.parameters),
            "implementation_ref": self.implementation_ref,
            "transform_chain": list(self.transform_chain),
        }
        metadata["definition_hash"] = _sha256(metadata)
        return metadata


@dataclass(frozen=True)
class FactorAdmissionRecord:
    """Alpha Bench 对一个确切因子实例的不可变分类证据。"""

    factor_ref: str
    output_column: str
    parameters_sha256: str
    state: str
    bench_run_id: str
    policy_sha256: str
    report_sha256: str

    def __post_init__(self) -> None:
        factor_id, separator, version = str(self.factor_ref).rpartition("@")
        if not separator:
            raise ValueError("factor_ref 必须包含显式版本")
        _validate_identifier(factor_id, name="factor_id")
        if not _VERSION_PATTERN.fullmatch(version):
            raise ValueError("factor_ref 必须包含有效 SemVer")
        _validate_identifier(self.output_column, name="output_column")
        if self.state not in FACTOR_ADMISSION_STATES:
            raise ValueError(
                f"state 必须属于 {FACTOR_ADMISSION_STATES}: "
                f"{self.state!r}"
            )
        if not str(self.bench_run_id).strip():
            raise ValueError("bench_run_id 不能为空")
        for name in (
            "parameters_sha256",
            "policy_sha256",
            "report_sha256",
        ):
            if not _SHA256_PATTERN.fullmatch(str(getattr(self, name))):
                raise ValueError(f"{name} 必须是 SHA-256")

    def to_dict(self) -> dict[str, str]:
        return {
            "factor_ref": self.factor_ref,
            "output_column": self.output_column,
            "parameters_sha256": self.parameters_sha256,
            "state": self.state,
            "bench_run_id": self.bench_run_id,
            "policy_sha256": self.policy_sha256,
            "report_sha256": self.report_sha256,
        }


class AlphaZoo:
    """候选因子库的深 Module。

    Interface 集中注册、版本身份、参数哈希、输入/输出矩阵完整性、
    版本化计算和 Alpha Bench 证据投影。它不读取配置，也不修改
    Strategy Specification。
    """

    def __init__(
        self,
        definitions: Iterable[FactorDefinition] = (),
    ) -> None:
        self._definitions: dict[str, FactorDefinition] = {}
        for definition in definitions:
            self.register(definition)

    @property
    def factor_refs(self) -> tuple[str, ...]:
        return tuple(sorted(self._definitions))

    @property
    def output_columns(self) -> tuple[str, ...]:
        return tuple(
            self._definitions[reference].output_column
            for reference in self.factor_refs
        )

    def register(self, definition: FactorDefinition) -> None:
        if not isinstance(definition, FactorDefinition):
            raise TypeError("只能注册 FactorDefinition")
        if definition.factor_ref in self._definitions:
            raise ValueError(f"重复因子定义: {definition.factor_ref}")
        self._definitions[definition.factor_ref] = definition

    def get(self, factor_ref: str) -> FactorDefinition:
        reference = str(factor_ref)
        if "@" not in reference:
            raise KeyError("factor_ref 必须显式包含 @version")
        try:
            return self._definitions[reference]
        except KeyError:
            raise KeyError(f"未注册因子: {reference}") from None

    def ref_for_output(
        self,
        output_column: str,
        *,
        version: str | None = None,
    ) -> str:
        """把输出别名解析为唯一的版本化因子身份。"""
        matches = [
            definition.factor_ref
            for definition in self._definitions.values()
            if definition.output_column == str(output_column)
            and (version is None or definition.version == str(version))
        ]
        if not matches:
            raise KeyError(f"未注册因子别名: {output_column}")
        if len(matches) > 1:
            raise ValueError(
                "输出别名对应多个版本，必须显式选择 factor_ref: "
                f"{output_column} -> {', '.join(sorted(matches))}"
            )
        return matches[0]

    def metadata_frame(self) -> pd.DataFrame:
        return pd.DataFrame(
            [
                self._definitions[reference].metadata()
                for reference in self.factor_refs
            ]
        )

    def parameters(
        self,
        factor_ref: str,
        overrides: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        definition = self.get(factor_ref)
        resolved = _thaw_json(definition.parameters)
        if overrides:
            resolved.update(_thaw_json(_freeze_json(dict(overrides))))
        return resolved

    def parameter_hash(
        self,
        factor_ref: str,
        parameters: Mapping[str, Any] | None = None,
    ) -> str:
        return _sha256(self.parameters(factor_ref, parameters))

    def _normalise_input(
        self,
        definition: FactorDefinition,
        prices: pd.DataFrame,
    ) -> pd.DataFrame:
        if not isinstance(prices, pd.DataFrame):
            raise TypeError("prices 必须是 DataFrame")
        required = {
            "date",
            "code",
            *definition.required_columns,
        }
        missing = sorted(required - set(prices.columns))
        if missing:
            raise ValueError(
                f"{definition.factor_ref} 缺少输入列: "
                f"{', '.join(missing)}"
            )
        available_any = [
            column
            for column in definition.required_any_columns
            if column in prices.columns
        ]
        if len(available_any) < definition.min_required_any:
            raise ValueError(
                f"{definition.factor_ref} 可选输入列不足: "
                f"要求 {definition.min_required_any}/"
                f"{len(definition.required_any_columns)}, "
                f"实际 {len(available_any)}"
            )
        frame = prices.copy()
        frame["date"] = pd.to_datetime(
            frame["date"],
            errors="raise",
        ).dt.normalize()
        frame["code"] = frame["code"].astype(str)
        duplicated = frame.duplicated(["date", "code"], keep=False)
        if duplicated.any():
            raise ValueError(
                f"{definition.factor_ref} 输入存在重复 date+code: "
                f"{int(duplicated.sum())} 行"
            )
        return frame.sort_values(["date", "code"]).reset_index(drop=True)

    def compute(
        self,
        factor_ref: str,
        prices: pd.DataFrame,
        parameters: Mapping[str, Any] | None = None,
    ) -> pd.DataFrame:
        definition = self.get(factor_ref)
        frame = self._normalise_input(definition, prices)
        calculated = definition.calculator(
            frame.copy(),
            self.parameters(factor_ref, parameters),
        )
        if not isinstance(calculated, pd.DataFrame):
            raise TypeError(
                f"{factor_ref} calculator 必须返回 DataFrame"
            )
        expected_columns = {"date", "code", "value"}
        if set(calculated.columns) != expected_columns:
            raise ValueError(
                f"{factor_ref} 输出必须且只能包含 date/code/value"
            )
        output = calculated.copy()
        output["date"] = pd.to_datetime(
            output["date"],
            errors="raise",
        ).dt.normalize()
        output["code"] = output["code"].astype(str)
        duplicated = output.duplicated(["date", "code"], keep=False)
        if duplicated.any():
            raise ValueError(
                f"{factor_ref} 输出存在重复 date+code: "
                f"{int(duplicated.sum())} 行"
            )
        output = output.sort_values(["date", "code"]).reset_index(drop=True)
        expected_keys = frame[["date", "code"]]
        actual_keys = output[["date", "code"]]
        if not actual_keys.equals(expected_keys):
            raise ValueError(
                f"{factor_ref} 输出静默缩小、扩大或改变 date+code 矩阵"
            )
        numeric = pd.to_numeric(output["value"], errors="coerce")
        invalid = output["value"].notna() & numeric.isna()
        if invalid.any():
            raise ValueError(f"{factor_ref} 输出包含非数值 value")
        output["value"] = numeric

        if definition.neutralize_by:
            exposure = frame[
                ["date", "code", definition.neutralize_by]
            ]
            output = output.merge(
                exposure,
                on=["date", "code"],
                how="left",
                validate="one_to_one",
            )
            output = industry_neutral(
                output,
                "value",
                industry_col=definition.neutralize_by,
            )
        if definition.standardize:
            output = cross_section_zscore(output, "value")
        return output[["date", "code", "value"]].rename(
            columns={"value": definition.output_column}
        )

    def compute_many(
        self,
        prices: pd.DataFrame,
        factor_refs: Iterable[str],
        parameters: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> pd.DataFrame:
        references = list(dict.fromkeys(map(str, factor_refs)))
        if not references:
            raise ValueError("factor_refs 不能为空")
        if not isinstance(prices, pd.DataFrame):
            raise TypeError("prices 必须是 DataFrame")
        missing_keys = sorted({"date", "code"} - set(prices.columns))
        if missing_keys:
            raise ValueError(
                "Alpha Zoo 缺少输入列: " + ", ".join(missing_keys)
            )
        definitions = [self.get(reference) for reference in references]
        aliases = [definition.output_column for definition in definitions]
        if len(set(aliases)) != len(aliases):
            raise ValueError("批量计算存在 output_column 冲突")
        base = prices[["date", "code"]].copy()
        base["date"] = pd.to_datetime(base["date"], errors="raise").dt.normalize()
        base["code"] = base["code"].astype(str)
        duplicated = base.duplicated(["date", "code"], keep=False)
        if duplicated.any():
            raise ValueError(
                "Alpha Zoo 输入存在重复 date+code: "
                f"{int(duplicated.sum())} 行"
            )
        result = base.sort_values(["date", "code"]).reset_index(drop=True)
        supplied = parameters or {}
        for definition in definitions:
            factor = self.compute(
                definition.factor_ref,
                prices,
                supplied.get(definition.factor_ref),
            )
            result = result.merge(
                factor,
                on=["date", "code"],
                how="left",
                validate="one_to_one",
            )
        return result

    def snapshot(
        self,
        *,
        admissions: Iterable[FactorAdmissionRecord] = (),
    ) -> dict[str, Any]:
        evidence: dict[str, FactorAdmissionRecord] = {}
        for record in admissions:
            if not isinstance(record, FactorAdmissionRecord):
                raise TypeError("admissions 只能包含 FactorAdmissionRecord")
            definition = self.get(record.factor_ref)
            if record.output_column != definition.output_column:
                raise ValueError(
                    f"{record.factor_ref} output_column 与定义不一致"
                )
            expected_hash = self.parameter_hash(record.factor_ref)
            if record.parameters_sha256 != expected_hash:
                raise ValueError(
                    f"{record.factor_ref} 参数哈希与当前实例不一致"
                )
            if record.factor_ref in evidence:
                raise ValueError(
                    f"重复准入证据: {record.factor_ref}"
                )
            evidence[record.factor_ref] = record

        metadata = [
            self._definitions[reference].metadata()
            for reference in self.factor_refs
        ]
        factors: list[dict[str, Any]] = []
        for row in metadata:
            record = evidence.get(row["factor_ref"])
            factors.append(
                {
                    **row,
                    "parameters_sha256": self.parameter_hash(
                        row["factor_ref"]
                    ),
                    "classification": (
                        record.state if record is not None else "candidate"
                    ),
                    "admission": (
                        record.to_dict() if record is not None else None
                    ),
                }
            )
        payload: dict[str, Any] = {
            "schema_version": ALPHA_ZOO_SCHEMA_VERSION,
            "zoo_hash": _sha256(metadata),
            "factors": factors,
        }
        payload["snapshot_hash"] = _sha256(payload)
        return payload

    def admission_records(
        self,
        bench_summary: pd.DataFrame,
        *,
        bench_run_id: str,
        policy_sha256: str,
        report_sha256: str,
        factor_bindings: Mapping[str, str] | None = None,
    ) -> list[FactorAdmissionRecord]:
        """把 Alpha Bench 输出别名投影为版本化因子证据。"""
        required = {"factor", "state"}
        missing = sorted(required - set(bench_summary.columns))
        if missing:
            raise ValueError(
                "Alpha Bench summary 缺少列: " + ", ".join(missing)
            )
        duplicated = bench_summary["factor"].astype(str).duplicated(
            keep=False
        )
        if duplicated.any():
            raise ValueError("Alpha Bench summary 存在重复 factor")
        bindings = {
            str(output): str(reference)
            for output, reference in (factor_bindings or {}).items()
        }
        outputs = set(bench_summary["factor"].astype(str))
        extra_bindings = sorted(set(bindings) - outputs)
        if extra_bindings:
            raise ValueError(
                "factor_bindings 包含未评测别名: "
                + ", ".join(extra_bindings)
            )
        records: list[FactorAdmissionRecord] = []
        for row in bench_summary.itertuples(index=False):
            output_column = str(row.factor)
            try:
                factor_ref = bindings.get(output_column) or self.ref_for_output(
                    output_column
                )
                definition = self.get(factor_ref)
            except KeyError:
                raise ValueError(
                    "Alpha Bench 使用了未注册因子别名: "
                    f"{output_column}"
                ) from None
            if definition.output_column != output_column:
                raise ValueError(
                    f"factor_bindings 与输出别名不一致: {output_column}"
                )
            records.append(
                FactorAdmissionRecord(
                    factor_ref=definition.factor_ref,
                    output_column=output_column,
                    parameters_sha256=self.parameter_hash(
                        definition.factor_ref
                    ),
                    state=str(row.state),
                    bench_run_id=str(bench_run_id),
                    policy_sha256=str(policy_sha256),
                    report_sha256=str(report_sha256),
                )
            )
        return records

    def write_snapshot(
        self,
        path: str | Path,
        *,
        admissions: Iterable[FactorAdmissionRecord] = (),
    ) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.snapshot(admissions=admissions)
        fd, raw = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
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


def _momentum_adapter(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    return momentum(
        prices,
        lookback=int(parameters["lookback"]),
        skip=int(parameters["skip"]),
    )


def _low_volatility_adapter(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    return volatility_quality(
        prices,
        lookback=int(parameters["lookback"]),
    )


def _financial_value_adapter(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    if bool(parameters.get("fallback_to_proxy", False)):
        raise ValueError(
            "Alpha Zoo financial_value 禁止使用价格代理"
        )
    return financial_value(
        prices,
        metric_weights=dict(parameters["metric_weights"]),
        fallback_to_proxy=False,
        min_metrics_per_stock=int(
            parameters["min_metrics_per_stock"]
        ),
    )


def build_default_alpha_zoo(
    *,
    value_financial_weights: Mapping[str, float] | None = None,
    financial_fallback_to_proxy: bool = False,
    financial_min_metrics_per_stock: int = 3,
) -> AlphaZoo:
    """注册当前 Strategy Specification 已使用的三个因子 Adapter。"""
    if financial_fallback_to_proxy:
        raise ValueError(
            "正式 financial_value 定义禁止 fallback_to_proxy"
        )
    metric_weights = dict(
        value_financial_weights or DEFAULT_VALUE_FINANCIAL_WEIGHTS
    )
    if not metric_weights or not any(
        float(weight) > 0 for weight in metric_weights.values()
    ):
        raise ValueError("financial_value 至少需要一个正权重财务指标")
    if int(financial_min_metrics_per_stock) <= 0:
        raise ValueError(
            "financial_min_metrics_per_stock 必须为正整数"
        )
    return AlphaZoo(
        [
            FactorDefinition(
                factor_id="momentum",
                version="1.0.0",
                output_column="mom",
                display_name="中期动量",
                description="过去 120 个交易日收益，跳过最近 20 日。",
                family="momentum",
                direction="higher_is_better",
                required_columns=("close", "industry"),
                data_dependencies=("daily_price", "industry"),
                parameters={"lookback": 120, "skip": 20},
                calculator=_momentum_adapter,
                neutralize_by="industry",
                standardize=True,
            ),
            FactorDefinition(
                factor_id="low_volatility",
                version="1.0.0",
                output_column="low_vol",
                display_name="低波动",
                description="过去 60 个交易日年化波动率取负。",
                family="volatility",
                direction="higher_is_better",
                required_columns=("close", "industry"),
                data_dependencies=("daily_price", "industry"),
                parameters={"lookback": 60},
                calculator=_low_volatility_adapter,
                neutralize_by="industry",
                standardize=True,
            ),
            FactorDefinition(
                factor_id="financial_value",
                version="1.0.0",
                output_column="value",
                display_name="财务价值质量",
                description=(
                    "按公告日 PIT 对齐的盈利能力与成长指标截面合成。"
                ),
                family="fundamental",
                direction="higher_is_better",
                required_columns=("industry", "financial_ann_date"),
                required_any_columns=tuple(metric_weights),
                min_required_any=min(
                    int(financial_min_metrics_per_stock),
                    len(metric_weights),
                ),
                data_dependencies=("financial_snapshot", "industry"),
                parameters={
                    "metric_weights": metric_weights,
                    "fallback_to_proxy": False,
                    "min_metrics_per_stock": int(
                        financial_min_metrics_per_stock
                    ),
                },
                calculator=_financial_value_adapter,
                requires_pit=True,
                neutralize_by="industry",
                standardize=True,
            ),
        ]
    )


def file_sha256(path: str | Path) -> str:
    """为 Alpha Bench 报告生成准入证据哈希。"""
    return _sha256_file(Path(path))


def policy_sha256(policy: Mapping[str, Any]) -> str:
    """为 Alpha Bench policy 生成 canonical SHA-256。"""
    return _sha256(policy)


__all__ = [
    "ALPHA_ZOO_SCHEMA_VERSION",
    "FACTOR_ADMISSION_STATES",
    "FACTOR_DIRECTIONS",
    "AlphaZoo",
    "FactorAdmissionRecord",
    "FactorDefinition",
    "build_default_alpha_zoo",
    "file_sha256",
    "policy_sha256",
]
