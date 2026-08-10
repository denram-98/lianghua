"""风险批准目标、可成交计划与实际仿真组合的只读偏差审查。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd


PORTFOLIO_DRIFT_SCHEMA_VERSION = 1
PORTFOLIO_DRIFT_STATES = (
    "aligned",
    "material_drift",
    "insufficient_data",
    "invalid",
)
CASH_CODE = "__CASH__"

_SNAPSHOT_NUMERIC_COLUMNS = (
    "risk_approved_weight",
    "normalized_target_weight",
    "capacity_adjusted_target_weight",
    "pretrade_current_weight",
    "executable_weight",
    "postcost_open_actual_weight",
)
_SNAPSHOT_COLUMNS = {
    "signal_date",
    "execute_date",
    "code",
    *_SNAPSHOT_NUMERIC_COLUMNS,
    "is_blocked",
    "block_reason",
    "is_deferred",
    "open_verified",
    "valuation_price",
}


def _clean(value: Any) -> Any:
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    if isinstance(value, np.generic):
        return _clean(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return _clean(value)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {str(key): _clean(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _atomic_write_text(path: Path, content: str) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_write_csv(path: Path, frame: pd.DataFrame) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    os.close(fd)
    temporary = Path(raw)
    try:
        frame.to_csv(temporary, index=False)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class PortfolioDriftPolicy:
    """冻结的三层组合偏差容忍度。"""

    max_target_to_executable_l1: float = 0.10
    max_executable_to_actual_l1: float = 0.10
    max_total_l1: float = 0.10
    max_name_abs_drift: float = 0.05
    max_unexplained_residual: float = 1e-8
    tolerance: float = 1e-8

    def __post_init__(self) -> None:
        for field, value in asdict(self).items():
            number = float(value)
            if not math.isfinite(number) or number < 0:
                raise ValueError(f"{field} 必须为有限非负数")
        if self.tolerance <= 0:
            raise ValueError("tolerance 必须为正数")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StatefulPortfolioDriftEvidence:
    """持仓状态机 Adapter 的同源完整证据。"""

    target_weights: pd.DataFrame
    execution_snapshots: pd.DataFrame
    actual_close_weights: pd.DataFrame
    ledger: pd.DataFrame
    trades: pd.DataFrame
    adapter_name: str


@dataclass
class VectorPortfolioDriftEvidence:
    """旧向量回测 Adapter；没有逐码可成交计划时必须降级。"""

    target_weights: pd.DataFrame
    actual_close_weights: pd.DataFrame
    adapter_name: str


@dataclass
class PortfolioDriftResult:
    positions: pd.DataFrame
    events: pd.DataFrame
    attribution: pd.DataFrame
    policy: PortfolioDriftPolicy
    run_id: str
    adapter_name: str
    overall_state: str
    drift_state: str
    validity_issues: tuple[str, ...]
    auto_modify_strategy: bool = False
    auto_modify_execution: bool = False
    artifact_records: tuple[dict[str, Any], ...] = ()

    def require_acceptable(self) -> None:
        if self.overall_state == "invalid":
            detail = "; ".join(self.validity_issues[:5])
            raise ValueError(f"组合偏差证据无效，拒绝继续: {detail}")
        if self.drift_state == "material_drift":
            raise ValueError("组合偏差超过冻结门槛，拒绝把结果视为策略忠实回放")

    def report(self) -> dict[str, Any]:
        policy = self.policy.to_dict()
        payload = {
            "schema_version": PORTFOLIO_DRIFT_SCHEMA_VERSION,
            "run_id": self.run_id,
            "adapter_name": self.adapter_name,
            "overall_state": self.overall_state,
            "drift_state": self.drift_state,
            "validity_issues": list(self.validity_issues),
            "auto_modify_strategy": False,
            "auto_modify_execution": False,
            "policy": policy,
            "policy_sha256": _sha256(policy),
            "methodology": {
                "theoretical_layer": "risk_approved_target_weights",
                "executable_layer": "execution_state_machine_planned_open_weights",
                "actual_layer": "post_execution_close_weights",
                "alignment": "union_of_codes_plus_explicit_cash",
                "distance": "one_half_l1_including_cash",
                "pre_risk_raw_target_available": False,
                "capacity_modelled": False,
                "automatic_remediation": False,
            },
            "artifact_records": list(self.artifact_records),
            "events": _records(self.events),
        }
        payload["report_sha256"] = _sha256(payload)
        return payload

    def _markdown(self) -> str:
        lines = [
            "# Portfolio Drift Review",
            "",
            f"- Run ID: `{self.run_id}`",
            f"- Adapter: `{self.adapter_name}`",
            f"- 证据状态: `{self.overall_state}`",
            f"- 偏差状态: `{self.drift_state}`",
            "- 自动修改策略: 否",
            "- 自动修改执行: 否",
            "",
            "## 三层口径",
            "",
            "- 理论目标：信号日经正式风险约束批准后的 Target Weights。",
            "- 可成交目标：执行状态机在开盘约束下形成的成本前 planned weights。",
            "- 实际组合：成交、成本及日内价格漂移后的收盘权重。",
            "- 当前不存在独立 pre-risk 原始组合，不对其伪造归因。",
            "- 当前成交量参与率未执行，不声称可成交目标包含容量约束。",
            "",
            "## 有效性问题",
            "",
        ]
        if self.validity_issues:
            lines.extend(f"- `{issue}`" for issue in self.validity_issues)
        else:
            lines.append("- 无")
        lines.extend(["", "## 调仓事件", ""])
        if self.events.empty:
            lines.append("- 无可审查事件")
        else:
            for row in self.events.itertuples():
                lines.append(
                    f"- {row.signal_date} → {row.execute_date}: "
                    f"target→executable={row.target_to_executable_l1:.6f}, "
                    f"executable→actual={row.executable_to_actual_l1:.6f}, "
                    f"total={row.total_l1:.6f}, state={row.state}"
                )
        return "\n".join(lines) + "\n"

    def write(self, output_dir: str | Path) -> list[Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        positions_path = target / "portfolio_drift_positions.csv"
        events_path = target / "portfolio_drift_events.csv"
        attribution_path = target / "portfolio_drift_attribution.csv"
        report_path = target / "portfolio_drift_report.json"
        markdown_path = target / "portfolio_drift.md"
        _atomic_write_csv(positions_path, self.positions)
        _atomic_write_csv(events_path, self.events)
        _atomic_write_csv(attribution_path, self.attribution)
        records = tuple(
            {
                "path": path.name,
                "sha256": _file_sha256(path),
                "bytes": path.stat().st_size,
            }
            for path in (positions_path, events_path, attribution_path)
        )
        self.artifact_records = records
        _atomic_write_text(
            report_path,
            json.dumps(
                self.report(),
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
            + "\n",
        )
        _atomic_write_text(markdown_path, self._markdown())
        return [
            positions_path,
            events_path,
            attribution_path,
            report_path,
            markdown_path,
        ]


def _normalise_targets(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("target_weights 必须是 DataFrame")
    required = {"date", "code", "weight"}
    missing = sorted(required - set(frame.columns))
    if missing and not frame.empty:
        raise ValueError("target_weights 缺少列: " + ", ".join(missing))
    if frame.empty:
        return pd.DataFrame(columns=["signal_date", "code", "weight"])
    result = frame.copy(deep=True)
    source = result["signal_date"] if "signal_date" in result else result["date"]
    result["signal_date"] = pd.to_datetime(source).dt.normalize()
    result["code"] = result["code"].astype(str)
    result["weight"] = pd.to_numeric(result["weight"], errors="raise")
    if result[["signal_date", "code"]].duplicated().any():
        raise ValueError("target_weights signal_date+code 必须唯一")
    values = result["weight"].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("target_weights.weight 必须有限且非负")
    return result[["signal_date", "code", "weight"]].sort_values(
        ["signal_date", "code"]
    )


def _normalise_snapshots(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("execution_snapshots 必须是 DataFrame")
    missing = sorted(_SNAPSHOT_COLUMNS - set(frame.columns))
    if missing:
        raise ValueError("execution_snapshots 缺少列: " + ", ".join(missing))
    result = frame.copy(deep=True)
    for column in ("signal_date", "execute_date"):
        result[column] = pd.to_datetime(result[column]).dt.normalize()
    result["code"] = result["code"].astype(str)
    if result[["execute_date", "code"]].duplicated().any():
        raise ValueError("execution_snapshots execute_date+code 必须唯一")
    for column in _SNAPSHOT_NUMERIC_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="raise")
        values = result[column].to_numpy(dtype=float)
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError(f"execution_snapshots.{column} 必须有限且非负")
    for column in ("is_blocked", "is_deferred", "open_verified"):
        result[column] = result[column].fillna(False).astype(bool)
    result["block_reason"] = result["block_reason"].fillna("").astype(str)
    mappings = result.groupby("execute_date")["signal_date"].nunique()
    if (mappings != 1).any():
        raise ValueError("每个 execute_date 必须只对应一个 signal_date")
    if (result["execute_date"] <= result["signal_date"]).any():
        raise ValueError("execute_date 必须严格晚于 signal_date")
    return result.sort_values(["execute_date", "code"]).reset_index(drop=True)


def _normalise_actual(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("actual_close_weights 必须是 DataFrame")
    result = frame.copy(deep=True)
    result.index = pd.to_datetime(result.index).normalize()
    result.index.name = "date"
    if result.index.duplicated().any():
        raise ValueError("actual_close_weights date 必须唯一")
    result.columns = result.columns.astype(str)
    if result.columns.duplicated().any():
        raise ValueError("actual_close_weights code 必须唯一")
    try:
        result = result.astype(float)
    except (TypeError, ValueError) as exc:
        raise ValueError("actual_close_weights 必须全部可转换为数值") from exc
    values = result.to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("actual_close_weights 必须有限且非负")
    return result.sort_index()


def _normalise_ledger(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("ledger 必须是 DataFrame")
    required = {"date", "cash", "holdings_value", "nav", "n_holdings"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError("ledger 缺少列: " + ", ".join(missing))
    result = frame.copy(deep=True)
    result["date"] = pd.to_datetime(result["date"]).dt.normalize()
    if result["date"].duplicated().any():
        raise ValueError("ledger date 必须唯一")
    for column in ("cash", "holdings_value", "nav", "n_holdings"):
        result[column] = pd.to_numeric(result[column], errors="raise")
        if not np.isfinite(result[column].to_numpy(dtype=float)).all():
            raise ValueError(f"ledger.{column} 必须有限")
    return result.set_index("date").sort_index()


def _l1(left: dict[str, float], right: dict[str, float]) -> float:
    codes = set(left) | set(right)
    return 0.5 * float(sum(abs(left.get(code, 0.0) - right.get(code, 0.0)) for code in codes))


def _with_cash(values: dict[str, float], tolerance: float) -> dict[str, float]:
    gross = float(sum(values.values()))
    cash = 1.0 - gross
    if abs(cash) <= tolerance:
        cash = 0.0
    return {**values, CASH_CODE: cash}


def _attribution_code(row: pd.Series, *, cash: bool) -> str:
    if cash and abs(row["target_to_executable_drift"]) > 1e-12:
        return "RISK_BUDGET_OVERRIDE"
    if bool(row.get("is_deferred", False)):
        return "DEFERRED_CAPACITY"
    if bool(row.get("is_blocked", False)):
        reason = str(row.get("block_reason", "")).upper()
        return {
            "LIMIT_UP": "BLOCKED_LIMIT_UP",
            "LIMIT_DOWN": "BLOCKED_LIMIT_DOWN",
            "SUSPENDED_OR_RESTRICTED": "BLOCKED_SUSPENDED_OR_RESTRICTED",
            "DATA_ERROR": "BLOCKED_DATA_ERROR",
            "SOURCE_CONFLICT": "BLOCKED_SOURCE_CONFLICT",
        }.get(reason, "BLOCKED_EXECUTION")
    if abs(row.get("normalized_target_weight", 0.0) - row["theoretical_weight"]) > 1e-12:
        return "RISK_BUDGET_OVERRIDE"
    if abs(row["target_to_executable_drift"]) > 1e-12:
        return "EXECUTABLE_REDISTRIBUTION"
    if abs(row.get("postcost_open_actual_weight", 0.0) - row["executable_weight"]) > 1e-12:
        return "COST_CASH_DRAG"
    if abs(row["executable_to_actual_drift"]) > 1e-12:
        return "OPEN_TO_CLOSE_PRICE_DRIFT"
    return "ALIGNED"


def _validate_trades(
    trades: pd.DataFrame,
    snapshots: pd.DataFrame,
    *,
    tolerance: float,
) -> list[str]:
    if trades.empty:
        return []
    frame = trades.copy(deep=True)
    required = {"execute_date", "code", "status", "shares", "block_reason"}
    missing = sorted(required - set(frame.columns))
    if missing:
        return ["trades_missing_columns:" + ",".join(missing)]
    frame["execute_date"] = pd.to_datetime(frame["execute_date"]).dt.normalize()
    frame["code"] = frame["code"].astype(str)
    if frame[["execute_date", "code"]].duplicated().any():
        return ["trades_execute_date_code_duplicate"]
    indexed = snapshots.set_index(["execute_date", "code"])
    issues: list[str] = []
    for row in frame.itertuples():
        key = (row.execute_date, row.code)
        date_text = pd.Timestamp(row.execute_date).strftime("%Y-%m-%d")
        if key not in indexed.index:
            issues.append(f"trade_missing_execution_snapshot:{date_text}:{row.code}")
            continue
        plan = indexed.loc[key]
        if str(row.status) == "blocked":
            if not bool(plan["is_blocked"]):
                issues.append(f"blocked_trade_plan_mismatch:{date_text}:{row.code}")
            if abs(float(row.shares)) > tolerance:
                issues.append(f"blocked_trade_has_fill:{date_text}:{row.code}")
            if not str(row.block_reason).strip():
                issues.append(f"blocked_trade_reason_missing:{date_text}:{row.code}")
    return issues


def _empty_result(
    *,
    policy: PortfolioDriftPolicy,
    run_id: str,
    adapter_name: str,
    issue: str,
) -> PortfolioDriftResult:
    return PortfolioDriftResult(
        positions=pd.DataFrame(),
        events=pd.DataFrame(),
        attribution=pd.DataFrame(),
        policy=policy,
        run_id=run_id,
        adapter_name=adapter_name,
        overall_state="insufficient_data",
        drift_state="insufficient_data",
        validity_issues=(issue,),
    )


def analyze_portfolio_drift(
    evidence: StatefulPortfolioDriftEvidence | VectorPortfolioDriftEvidence,
    *,
    policy: PortfolioDriftPolicy,
    run_id: str,
    validity_issues: Iterable[str] = (),
) -> PortfolioDriftResult:
    """对三层组合做 union 对齐、精确对账和确定性偏差归因。"""
    if not str(run_id).strip():
        raise ValueError("run_id 不能为空")
    if not isinstance(policy, PortfolioDriftPolicy):
        raise TypeError("policy 必须是 PortfolioDriftPolicy")
    if isinstance(evidence, VectorPortfolioDriftEvidence):
        _normalise_targets(evidence.target_weights)
        _normalise_actual(evidence.actual_close_weights)
        return _empty_result(
            policy=policy,
            run_id=str(run_id),
            adapter_name=str(evidence.adapter_name),
            issue=f"executable_plan_unavailable:{evidence.adapter_name}",
        )
    if not isinstance(evidence, StatefulPortfolioDriftEvidence):
        raise TypeError("evidence 类型不受支持")

    adapter_name = str(evidence.adapter_name).strip()
    if not adapter_name:
        raise ValueError("adapter_name 不能为空")
    targets = _normalise_targets(evidence.target_weights)
    snapshots = _normalise_snapshots(evidence.execution_snapshots)
    if snapshots.empty:
        return _empty_result(
            policy=policy,
            run_id=str(run_id),
            adapter_name=adapter_name,
            issue=f"execution_snapshots_empty:{adapter_name}",
        )
    actual = _normalise_actual(evidence.actual_close_weights)
    ledger = _normalise_ledger(evidence.ledger)
    issues = list(
        dict.fromkeys(
            str(issue) for issue in validity_issues if str(issue).strip()
        )
    )
    issues.extend(
        _validate_trades(
            evidence.trades,
            snapshots,
            tolerance=policy.tolerance,
        )
    )
    for row in snapshots[snapshots["is_blocked"]].itertuples():
        date_text = row.execute_date.strftime("%Y-%m-%d")
        if not str(row.block_reason).strip():
            issues.append(f"blocked_reason_missing:{date_text}:{row.code}")

    target_index = targets.set_index(["signal_date", "code"])["weight"]
    snapshot_index = snapshots.set_index(["signal_date", "code"])
    snapshot_signal_dates = set(snapshots["signal_date"])
    max_snapshot_signal = max(snapshot_signal_dates)
    for (signal_date, code), weight in target_index.items():
        if (
            signal_date not in snapshot_signal_dates
            and signal_date > max_snapshot_signal
        ):
            # 最后一个信号日没有后续交易日，不属于已执行偏差事件。
            continue
        date_text = pd.Timestamp(signal_date).strftime("%Y-%m-%d")
        if (signal_date, code) not in snapshot_index.index:
            issues.append(f"target_missing_execution_snapshot:{date_text}:{code}")
            continue
        observed = float(
            snapshot_index.loc[(signal_date, code), "risk_approved_weight"]
        )
        if not math.isclose(
            float(weight),
            observed,
            rel_tol=0.0,
            abs_tol=policy.tolerance,
        ):
            issues.append(f"target_snapshot_weight_mismatch:{date_text}:{code}")

    position_rows: list[dict[str, Any]] = []
    event_rows: list[dict[str, Any]] = []
    attribution_rows: list[dict[str, Any]] = []
    for execute_date, plan in snapshots.groupby("execute_date", sort=True):
        signal_date = pd.Timestamp(plan["signal_date"].iloc[0])
        date_text = pd.Timestamp(execute_date).strftime("%Y-%m-%d")
        signal_text = signal_date.strftime("%Y-%m-%d")
        if execute_date not in actual.index:
            issues.append(f"actual_date_missing:{date_text}")
            actual_row = pd.Series(dtype=float)
        else:
            actual_row = actual.loc[execute_date]
        if execute_date not in ledger.index:
            issues.append(f"ledger_date_missing:{date_text}")
            ledger_row = None
        else:
            ledger_row = ledger.loc[execute_date]

        plan_by_code = plan.set_index("code")
        plan_codes = set(plan_by_code.index)
        positive_actual = {
            str(code)
            for code, value in actual_row.items()
            if float(value) > policy.tolerance
        }
        for code in sorted(positive_actual - plan_codes):
            issues.append(
                f"actual_position_missing_execution_snapshot:{date_text}:{code}"
            )
        codes = sorted(plan_codes | positive_actual)
        theoretical = {
            code: float(plan_by_code.at[code, "risk_approved_weight"])
            if code in plan_codes
            else 0.0
            for code in codes
        }
        executable = {
            code: float(plan_by_code.at[code, "executable_weight"])
            if code in plan_codes
            else 0.0
            for code in codes
        }
        postcost_open = {
            code: float(plan_by_code.at[code, "postcost_open_actual_weight"])
            if code in plan_codes
            else 0.0
            for code in codes
        }
        actual_values = {
            code: float(actual_row.get(code, 0.0)) for code in codes
        }
        for label, values in (
            ("target", theoretical),
            ("executable", executable),
            ("postcost_open", postcost_open),
            ("actual", actual_values),
        ):
            gross = float(sum(values.values()))
            if gross > 1.0 + policy.tolerance:
                issues.append(f"{label}_gross_above_one:{date_text}")
        layers = {
            "theoretical": _with_cash(theoretical, policy.tolerance),
            "executable": _with_cash(executable, policy.tolerance),
            "postcost_open": _with_cash(postcost_open, policy.tolerance),
            "actual": _with_cash(actual_values, policy.tolerance),
        }
        if ledger_row is not None and float(ledger_row["nav"]) > 0:
            expected_gross = float(
                ledger_row["holdings_value"] / ledger_row["nav"]
            )
            actual_gross = float(sum(actual_values.values()))
            if not math.isclose(
                actual_gross,
                expected_gross,
                rel_tol=0.0,
                abs_tol=policy.tolerance,
            ):
                issues.append(f"ledger_actual_gross_mismatch:{date_text}")
            expected_cash = float(ledger_row["cash"] / ledger_row["nav"])
            if not math.isclose(
                layers["actual"][CASH_CODE],
                expected_cash,
                rel_tol=0.0,
                abs_tol=policy.tolerance,
            ):
                issues.append(f"ledger_actual_cash_mismatch:{date_text}")
            actual_n = sum(
                value > policy.tolerance for value in actual_values.values()
            )
            if actual_n != int(ledger_row["n_holdings"]):
                issues.append(f"ledger_actual_holdings_mismatch:{date_text}")

        for code in [*codes, CASH_CODE]:
            is_cash = code == CASH_CODE
            plan_row = (
                plan_by_code.loc[code] if code in plan_codes else pd.Series()
            )
            row = {
                "schema_version": PORTFOLIO_DRIFT_SCHEMA_VERSION,
                "run_id": str(run_id),
                "adapter_name": adapter_name,
                "signal_date": signal_text,
                "execute_date": date_text,
                "code": code,
                "is_cash": is_cash,
                "theoretical_weight": layers["theoretical"].get(code, 0.0),
                "normalized_target_weight": (
                    float(plan_row.get("normalized_target_weight", 0.0))
                    if not is_cash
                    else 1.0
                    - float(plan["normalized_target_weight"].sum())
                ),
                "capacity_adjusted_target_weight": (
                    float(
                        plan_row.get(
                            "capacity_adjusted_target_weight", 0.0
                        )
                    )
                    if not is_cash
                    else 1.0
                    - float(plan["capacity_adjusted_target_weight"].sum())
                ),
                "pretrade_current_weight": (
                    float(plan_row.get("pretrade_current_weight", 0.0))
                    if not is_cash
                    else 1.0
                    - float(plan["pretrade_current_weight"].sum())
                ),
                "executable_weight": layers["executable"].get(code, 0.0),
                "postcost_open_actual_weight": layers["postcost_open"].get(
                    code, 0.0
                ),
                "actual_weight": layers["actual"].get(code, 0.0),
                "is_blocked": (
                    bool(plan_row.get("is_blocked", False))
                    if not is_cash
                    else False
                ),
                "block_reason": (
                    str(plan_row.get("block_reason", ""))
                    if not is_cash
                    else ""
                ),
                "is_deferred": (
                    bool(plan_row.get("is_deferred", False))
                    if not is_cash
                    else False
                ),
            }
            row["target_to_executable_drift"] = (
                row["executable_weight"] - row["theoretical_weight"]
            )
            row["executable_to_actual_drift"] = (
                row["actual_weight"] - row["executable_weight"]
            )
            row["total_drift"] = (
                row["actual_weight"] - row["theoretical_weight"]
            )
            row["abs_total_drift"] = abs(row["total_drift"])
            row["attribution_code"] = _attribution_code(
                pd.Series(row), cash=is_cash
            )
            row["position_sha256"] = _sha256(row)
            position_rows.append(row)
            if row["attribution_code"] != "ALIGNED":
                attribution_rows.append(
                    {
                        "schema_version": PORTFOLIO_DRIFT_SCHEMA_VERSION,
                        "run_id": str(run_id),
                        "adapter_name": adapter_name,
                        "signal_date": signal_text,
                        "execute_date": date_text,
                        "code": code,
                        "attribution_code": row["attribution_code"],
                        "signed_drift": row["total_drift"],
                        "absolute_drift": row["abs_total_drift"],
                    }
                )

        target_l1 = _l1(layers["theoretical"], layers["executable"])
        execution_l1 = _l1(layers["executable"], layers["actual"])
        total_l1 = _l1(layers["theoretical"], layers["actual"])
        max_name = max(
            (
                abs(actual_values.get(code, 0.0) - theoretical.get(code, 0.0))
                for code in codes
            ),
            default=0.0,
        )
        material = (
            target_l1 > policy.max_target_to_executable_l1 + policy.tolerance
            or execution_l1
            > policy.max_executable_to_actual_l1 + policy.tolerance
            or total_l1 > policy.max_total_l1 + policy.tolerance
            or max_name > policy.max_name_abs_drift + policy.tolerance
        )
        event = {
            "schema_version": PORTFOLIO_DRIFT_SCHEMA_VERSION,
            "run_id": str(run_id),
            "adapter_name": adapter_name,
            "signal_date": signal_text,
            "execute_date": date_text,
            "target_gross": sum(theoretical.values()),
            "executable_gross": sum(executable.values()),
            "actual_gross": sum(actual_values.values()),
            "target_cash": layers["theoretical"][CASH_CODE],
            "executable_cash": layers["executable"][CASH_CODE],
            "actual_cash": layers["actual"][CASH_CODE],
            "target_to_executable_l1": target_l1,
            "executable_to_actual_l1": execution_l1,
            "total_l1": total_l1,
            "max_name_abs_drift": max_name,
            "blocked_count": int(plan["is_blocked"].sum()),
            "deferred_count": int(plan["is_deferred"].sum()),
            "state": "material_drift" if material else "aligned",
        }
        event["event_sha256"] = _sha256(event)
        event_rows.append(event)

    issues = list(dict.fromkeys(issues))
    positions = pd.DataFrame(position_rows)
    events = pd.DataFrame(event_rows)
    attribution = pd.DataFrame(attribution_rows)
    if issues:
        overall_state = "invalid"
        drift_state = "invalid"
    elif events.empty:
        overall_state = "insufficient_data"
        drift_state = "insufficient_data"
        issues.append("no_execution_events")
    else:
        overall_state = "complete"
        drift_state = (
            "material_drift"
            if events["state"].eq("material_drift").any()
            else "aligned"
        )
    return PortfolioDriftResult(
        positions=positions,
        events=events,
        attribution=attribution,
        policy=policy,
        run_id=str(run_id),
        adapter_name=adapter_name,
        overall_state=overall_state,
        drift_state=drift_state,
        validity_issues=tuple(issues),
    )


__all__ = [
    "CASH_CODE",
    "PORTFOLIO_DRIFT_SCHEMA_VERSION",
    "PORTFOLIO_DRIFT_STATES",
    "PortfolioDriftPolicy",
    "PortfolioDriftResult",
    "StatefulPortfolioDriftEvidence",
    "VectorPortfolioDriftEvidence",
    "analyze_portfolio_drift",
]
