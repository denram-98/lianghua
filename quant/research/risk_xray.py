"""实际仿真组合的集中度、行业、尾部与压力风险旁路证据。"""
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

from quant.risk import RiskLimits


RISK_XRAY_SCHEMA_VERSION = 1
_TRADING_DAYS = 252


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
class RiskXRayPolicy:
    """冻结的实际组合风险度量与假设压力契约。"""

    min_return_days: int = 60
    var_confidence: float = 0.95
    concentration_top_n: int = 5
    max_unknown_industry_weight: float = 0.01
    market_shock: float = -0.10
    industry_shock: float = -0.15
    single_name_shock: float = -0.20
    tolerance: float = 1e-8

    def __post_init__(self) -> None:
        if int(self.min_return_days) <= 0:
            raise ValueError("min_return_days 必须为正整数")
        if not 0.5 < float(self.var_confidence) < 1.0:
            raise ValueError("var_confidence 必须在 (0.5, 1) 内")
        if int(self.concentration_top_n) <= 0:
            raise ValueError("concentration_top_n 必须为正整数")
        if not 0 <= float(self.max_unknown_industry_weight) <= 1:
            raise ValueError("max_unknown_industry_weight 必须在 [0, 1] 内")
        for field in (
            "market_shock",
            "industry_shock",
            "single_name_shock",
        ):
            if float(getattr(self, field)) > 0:
                raise ValueError(f"{field} 必须是非正收益冲击")
        if float(self.tolerance) <= 0:
            raise ValueError("tolerance 必须为正数")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _limits_dict(limits: RiskLimits) -> dict[str, Any]:
    values = {
        "max_single_weight": float(limits.max_single_weight),
        "max_industry_weight": float(limits.max_industry_weight),
        "min_holdings": int(limits.min_holdings),
        "gross_leverage": float(limits.gross_leverage),
    }
    if values["max_single_weight"] < 0:
        raise ValueError("max_single_weight 不能为负数")
    if values["max_industry_weight"] < 0:
        raise ValueError("max_industry_weight 不能为负数")
    if values["min_holdings"] < 0:
        raise ValueError("min_holdings 不能为负数")
    if values["gross_leverage"] < 0:
        raise ValueError("gross_leverage 不能为负数")
    return values


@dataclass
class RiskXRayResult:
    """实际组合风险证据；风险突破与证据无效是两个独立状态。"""

    positions: pd.DataFrame
    daily: pd.DataFrame
    industries: pd.DataFrame
    breaches: pd.DataFrame
    stress: pd.DataFrame
    summary: dict[str, Any]
    policy: RiskXRayPolicy
    limits: RiskLimits
    run_id: str
    execution_evidence: str
    overall_state: str
    risk_state: str
    validity_issues: tuple[str, ...]
    auto_modify_strategy: bool = False
    artifact_records: tuple[dict[str, Any], ...] = ()

    def require_valid(self) -> None:
        if self.overall_state == "invalid":
            detail = "; ".join(self.validity_issues[:5])
            raise ValueError(f"Risk X-Ray 无效，拒绝继续: {detail}")
    def require_acceptable(self) -> None:
        self.require_valid()
        if self.risk_state == "breached":
            raise ValueError("Risk X-Ray 风险限额突破，拒绝标记正式运行成功")

    def report(self) -> dict[str, Any]:
        policy = self.policy.to_dict()
        limits = _limits_dict(self.limits)
        payload = {
            "schema_version": RISK_XRAY_SCHEMA_VERSION,
            "run_id": self.run_id,
            "overall_state": self.overall_state,
            "risk_state": self.risk_state,
            "execution_evidence": self.execution_evidence,
            "validity_issues": list(self.validity_issues),
            "auto_modify_strategy": False,
            "policy": policy,
            "policy_sha256": _sha256(policy),
            "limits": limits,
            "limits_sha256": _sha256(limits),
            "summary": _jsonable(self.summary),
            "methodology": {
                "portfolio_basis": "actual_close_weight_path",
                "industry_basis": "date_and_code_metadata_left_join",
                "missing_positions_dropped": False,
                "tail_risk": "historical_empirical_distribution",
                "stress": "deterministic_hypothetical_not_probability_forecast",
                "size_exposure": {
                    "state": "unavailable",
                    "reason": "pit_size_exposure_not_provided",
                    "proxy_used": False,
                },
                "beta_exposure": {
                    "state": "unavailable",
                    "reason": "benchmark_return_not_provided",
                    "proxy_used": False,
                },
            },
            "artifact_records": list(self.artifact_records),
            "breaches": _records(self.breaches),
            "stress_scenarios": _records(self.stress),
        }
        payload["report_sha256"] = _sha256(payload)
        return payload

    def _markdown(self) -> str:
        lines = [
            "# Risk X-Ray",
            "",
            f"- Run ID: `{self.run_id}`",
            f"- 证据状态: `{self.overall_state}`",
            f"- 风险状态: `{self.risk_state}`",
            f"- 执行证据: `{self.execution_evidence}`",
            "- 自动修改策略: `false`",
            "",
            "## 组合摘要",
            "",
            f"- 年化波动率: {float(self.summary.get('annualized_volatility', 0)):.4%}",
            f"- 最大回撤: {float(self.summary.get('max_drawdown', 0)):.4%}",
            f"- 历史 VaR 损失: {float(self.summary.get('historical_var_loss', 0)):.4%}",
            f"- 历史 CVaR 损失: {float(self.summary.get('historical_cvar_loss', 0)):.4%}",
            f"- 限额突破数: {int(self.summary.get('breach_count', 0))}",
            "",
            "## 假设压力场景",
            "",
            "| 场景 | 对象 | 暴露 | 冲击 | 组合收益 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        for row in self.stress.itertuples(index=False):
            lines.append(
                f"| {row.scenario} | {row.subject} | {row.exposure:.4%} | "
                f"{row.shock:.4%} | {row.projected_return:.4%} |"
            )
        if self.validity_issues:
            lines.extend(
                [
                    "",
                    "## 证据问题",
                    "",
                    *[f"- `{issue}`" for issue in self.validity_issues],
                ]
            )
        return "\n".join(lines).rstrip() + "\n"

    def write(self, output_dir: str | Path) -> list[Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        positions_path = target / "risk_xray_positions.csv"
        daily_path = target / "risk_xray_daily.csv"
        industries_path = target / "risk_xray_industries.csv"
        breaches_path = target / "risk_xray_breaches.csv"
        stress_path = target / "risk_xray_stress.csv"
        report_path = target / "risk_xray_report.json"
        markdown_path = target / "risk_xray.md"
        for path, frame in (
            (positions_path, self.positions),
            (daily_path, self.daily),
            (industries_path, self.industries),
            (breaches_path, self.breaches),
            (stress_path, self.stress),
        ):
            _atomic_write_csv(path, frame)
        _atomic_write_text(markdown_path, self._markdown())
        records = []
        for path in (
            positions_path,
            daily_path,
            industries_path,
            breaches_path,
            stress_path,
            markdown_path,
        ):
            records.append(
                {
                    "name": path.name,
                    "sha256": _file_sha256(path),
                    "size_bytes": path.stat().st_size,
                }
            )
        self.artifact_records = tuple(records)
        _atomic_write_text(
            report_path,
            json.dumps(
                self.report(),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
        )
        return [
            positions_path,
            daily_path,
            industries_path,
            breaches_path,
            stress_path,
            report_path,
            markdown_path,
        ]


def _normalise_index(index: pd.Index, *, label: str) -> pd.DatetimeIndex:
    try:
        dates = pd.DatetimeIndex(pd.to_datetime(index, errors="raise")).normalize()
    except Exception as exc:
        raise ValueError(f"{label} index 必须是日期") from exc
    if dates.duplicated().any():
        raise ValueError(f"{label} 日期归一化后重复")
    return dates


def _normalise_weights(
    weights: pd.DataFrame, *, tolerance: float
) -> pd.DataFrame:
    if not isinstance(weights, pd.DataFrame):
        raise TypeError("weights 必须是 DataFrame")
    frame = weights.copy(deep=True)
    frame.index = _normalise_index(frame.index, label="weights")
    columns = [str(column) for column in frame.columns]
    if len(columns) != len(set(columns)):
        raise ValueError("weights code 列必须唯一")
    frame.columns = columns
    try:
        frame = frame.apply(pd.to_numeric, errors="raise").astype(float)
    except Exception as exc:
        raise ValueError("weights 必须全部可转换为数值") from exc
    values = frame.to_numpy(dtype=float, copy=False)
    if not np.isfinite(values).all():
        raise ValueError("weights 不能包含 NaN 或无穷值")
    if (values < -tolerance).any():
        raise ValueError("Risk X-Ray 当前只接受 long-only 非负权重")
    frame = frame.clip(lower=0.0)
    return frame.sort_index()


def _normalise_series(
    values: pd.Series | None,
    *,
    label: str,
    dates: pd.DatetimeIndex,
    required: bool,
) -> pd.Series:
    if values is None:
        if required:
            raise TypeError(f"{label} 必须是 Series")
        return pd.Series(0.0, index=dates, name=label, dtype=float)
    if not isinstance(values, pd.Series):
        raise TypeError(f"{label} 必须是 Series")
    series = values.copy(deep=True)
    series.index = _normalise_index(series.index, label=label)
    try:
        series = pd.to_numeric(series, errors="raise").astype(float)
    except Exception as exc:
        raise ValueError(f"{label} 必须全部可转换为数值") from exc
    if not np.isfinite(series.to_numpy(dtype=float)).all():
        raise ValueError(f"{label} 不能包含 NaN 或无穷值")
    if set(series.index) != set(dates):
        raise ValueError(f"{label} 日期必须与 weights 完全一致")
    return series.reindex(dates)


def _normalise_prices(prices: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(prices, pd.DataFrame):
        raise TypeError("prices 必须是 DataFrame")
    required = {"date", "code", "industry"}
    missing = sorted(required - set(prices.columns))
    if missing:
        raise ValueError("prices 缺少列: " + ", ".join(missing))
    frame = prices[["date", "code", "industry"]].copy(deep=True)
    frame["date"] = pd.to_datetime(frame["date"], errors="raise").dt.normalize()
    frame["code"] = frame["code"].astype(str)
    duplicated = frame.duplicated(["date", "code"], keep=False)
    if duplicated.any():
        raise ValueError(
            f"prices 存在重复 date+code: {int(duplicated.sum())} 行"
        )
    return frame.sort_values(["date", "code"]).reset_index(drop=True)


def _normalise_ledger(
    ledger: pd.DataFrame | None,
) -> pd.DataFrame:
    if ledger is None:
        return pd.DataFrame()
    if not isinstance(ledger, pd.DataFrame):
        raise TypeError("ledger 必须是 DataFrame")
    frame = ledger.copy(deep=True)
    if frame.empty:
        return frame
    if "date" not in frame.columns:
        raise ValueError("ledger 缺少列: date")
    frame["date"] = pd.to_datetime(
        frame["date"], errors="raise"
    ).dt.normalize()
    if frame["date"].duplicated().any():
        raise ValueError("ledger 存在重复 date")
    return frame.sort_values("date").reset_index(drop=True)


def _normalise_trades(
    trades: pd.DataFrame | None,
) -> tuple[pd.DataFrame, str]:
    if trades is None:
        return pd.DataFrame(), "unavailable"
    if not isinstance(trades, pd.DataFrame):
        raise TypeError("trades 必须是 DataFrame")
    frame = trades.copy(deep=True)
    if frame.empty:
        evidence = (
            "detailed"
            if {"code", "status", "cost", "execute_date"}.issubset(
                frame.columns
            )
            else "aggregate"
        )
        return frame, evidence
    required = {"execute_date"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError("trades 缺少列: " + ", ".join(missing))
    frame["execute_date"] = pd.to_datetime(
        frame["execute_date"], errors="raise"
    ).dt.normalize()
    detailed = {"code", "status", "cost"}.issubset(frame.columns)
    if not detailed:
        return frame.sort_values("execute_date").reset_index(drop=True), "aggregate"
    frame["code"] = frame["code"].astype(str)
    duplicated = frame.duplicated(["execute_date", "code"], keep=False)
    if duplicated.any():
        raise ValueError(
            "detailed trades 存在重复 execute_date+code: "
            f"{int(duplicated.sum())} 行"
        )
    frame["status"] = frame["status"].astype(str).str.lower()
    invalid_status = ~frame["status"].isin(["filled", "blocked"])
    if invalid_status.any():
        raise ValueError("detailed trades.status 只能是 filled 或 blocked")
    frame["cost"] = pd.to_numeric(frame["cost"], errors="raise")
    if not np.isfinite(frame["cost"].to_numpy(dtype=float)).all():
        raise ValueError("detailed trades.cost 必须有限")
    return (
        frame.sort_values(["execute_date", "code"]).reset_index(drop=True),
        "detailed",
    )


def _trade_ledger_issues(
    trades: pd.DataFrame,
    evidence: str,
    ledger: pd.DataFrame,
    *,
    tolerance: float,
) -> list[str]:
    if evidence != "detailed":
        return []
    if ledger.empty:
        return ["detailed_trades_without_ledger"] if not trades.empty else []
    indexed = ledger.set_index("date")
    issues: list[str] = []
    for execute_date, event in trades.groupby("execute_date", sort=True):
        date_text = pd.Timestamp(execute_date).strftime("%Y-%m-%d")
        if execute_date not in indexed.index:
            issues.append(f"trade_ledger_date_missing:{date_text}")
            continue
        row = indexed.loc[execute_date]
        trade_cost = float(event["cost"].sum())
        ledger_cost = float(
            pd.to_numeric(row.get("trade_cost", 0), errors="coerce")
        )
        if abs(trade_cost - ledger_cost) > tolerance * max(
            1.0, abs(trade_cost)
        ):
            issues.append(f"trade_ledger_cost_mismatch:{date_text}")
        blocked = int(event["status"].eq("blocked").sum())
        ledger_blocked = int(
            pd.to_numeric(row.get("blocked_orders", 0), errors="coerce")
        )
        if blocked != ledger_blocked:
            issues.append(f"trade_ledger_blocked_mismatch:{date_text}")
    return issues

def _weight_long(weights: pd.DataFrame) -> pd.DataFrame:
    index_name = weights.index.name or "date"
    frame = weights.copy()
    frame.index.name = index_name
    long = (
        frame.reset_index()
        .melt(id_vars=index_name, var_name="code", value_name="weight")
        .rename(columns={index_name: "date"})
    )
    return long


def _industry_evidence(
    weights: pd.DataFrame,
    prices: pd.DataFrame,
    *,
    run_id: str,
    tolerance: float,
) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    positive = _weight_long(weights)
    positive = positive[positive["weight"] > tolerance].copy()
    position_columns = [
        "schema_version",
        "run_id",
        "date",
        "code",
        "weight",
        "industry",
        "is_unknown_industry",
        "metadata_state",
        "snapshot_sha256",
    ]
    industry_columns = [
        "schema_version",
        "run_id",
        "date",
        "industry",
        "weight",
        "position_count",
        "is_unknown",
        "snapshot_sha256",
    ]
    if positive.empty:
        return (
            pd.DataFrame(columns=position_columns),
            pd.DataFrame(columns=industry_columns),
            [],
        )
    merged = positive.merge(
        prices,
        on=["date", "code"],
        how="left",
        validate="one_to_one",
        indicator=True,
    )
    missing_count = int(merged["_merge"].ne("both").sum())
    raw = merged["industry"].astype("string").str.strip()
    unknown = (
        merged["_merge"].ne("both")
        | merged["industry"].isna()
        | raw.eq("")
        | raw.str.upper().eq("UNKNOWN")
    )
    merged["industry"] = raw.mask(unknown, "UNKNOWN")
    merged["is_unknown_industry"] = unknown.astype(bool)
    merged["metadata_state"] = np.where(
        merged["_merge"].eq("both"), "observed", "missing"
    )
    positions = merged[
        [
            "date",
            "code",
            "weight",
            "industry",
            "is_unknown_industry",
            "metadata_state",
        ]
    ].copy()
    positions.insert(0, "run_id", run_id)
    positions.insert(0, "schema_version", RISK_XRAY_SCHEMA_VERSION)
    positions["date"] = positions["date"].dt.strftime("%Y-%m-%d")
    positions["snapshot_sha256"] = positions.apply(
        lambda row: _sha256(
            {
                "run_id": run_id,
                "date": row["date"],
                "code": row["code"],
                "weight": float(row["weight"]),
                "industry": row["industry"],
                "metadata_state": row["metadata_state"],
            }
        ),
        axis=1,
    )
    positions = positions.sort_values(
        ["date", "weight", "code"],
        ascending=[True, False, True],
        kind="stable",
        ignore_index=True,
    )
    grouped = (
        merged.groupby(["date", "industry"], sort=True, dropna=False)
        .agg(weight=("weight", "sum"), position_count=("code", "nunique"))
        .reset_index()
    )
    grouped["is_unknown"] = grouped["industry"].eq("UNKNOWN")
    grouped.insert(0, "run_id", run_id)
    grouped.insert(0, "schema_version", RISK_XRAY_SCHEMA_VERSION)
    grouped["date"] = grouped["date"].dt.strftime("%Y-%m-%d")
    grouped["snapshot_sha256"] = grouped.apply(
        lambda row: _sha256(
            {
                "run_id": run_id,
                "date": row["date"],
                "industry": row["industry"],
                "weight": float(row["weight"]),
                "position_count": int(row["position_count"]),
            }
        ),
        axis=1,
    )
    issues = (
        [f"portfolio_industry_metadata_missing:{missing_count}"]
        if missing_count
        else []
    )
    return positions, grouped, issues

def _ledger_metrics(
    ledger: pd.DataFrame,
    *,
    weights: pd.DataFrame,
    returns: pd.Series,
    turnover: pd.Series,
    tolerance: float,
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[str]]:
    if ledger.empty:
        return {}, []
    issues: list[str] = []
    weight_dates = set(weights.index)
    ledger_dates = set(pd.DatetimeIndex(ledger["date"]))
    if weight_dates != ledger_dates:
        issues.append("ledger_date_set_mismatch")
    indexed = ledger.set_index("date")
    metrics: dict[pd.Timestamp, dict[str, float]] = {}
    common = sorted(weight_dates & ledger_dates)
    for date in common:
        row = indexed.loc[date]
        metrics[date] = {
            "blocked_orders": float(
                pd.to_numeric(row.get("blocked_orders", 0), errors="coerce")
            ),
            "stale_price_holdings": float(
                pd.to_numeric(
                    row.get("stale_price_holdings", 0), errors="coerce"
                )
            ),
            "trade_cost_amount": float(
                pd.to_numeric(row.get("trade_cost", 0), errors="coerce")
            ),
            "conservation_error": float(
                pd.to_numeric(
                    row.get("conservation_error", 0), errors="coerce"
                )
            ),
        }
        actual_n = int((weights.loc[date] > tolerance).sum())
        if "n_holdings" in indexed.columns:
            ledger_n = int(pd.to_numeric(row["n_holdings"], errors="coerce"))
            if ledger_n != actual_n:
                issues.append(
                    f"ledger_n_holdings_mismatch:{date:%Y-%m-%d}"
                )
        if "turnover" in indexed.columns:
            ledger_turnover = float(
                pd.to_numeric(row["turnover"], errors="coerce")
            )
            if abs(ledger_turnover - float(turnover.loc[date])) > tolerance:
                issues.append(f"ledger_turnover_mismatch:{date:%Y-%m-%d}")
        if "conservation_error" in indexed.columns:
            nav_scale = max(
                1.0,
                abs(float(pd.to_numeric(row.get("nav", 1), errors="coerce"))),
            )
            if abs(metrics[date]["conservation_error"]) > tolerance * nav_scale:
                issues.append(f"ledger_conservation_error:{date:%Y-%m-%d}")
        if {"nav", "cash", "holdings_value"}.issubset(indexed.columns):
            nav = float(pd.to_numeric(row["nav"], errors="coerce"))
            cash = float(pd.to_numeric(row["cash"], errors="coerce"))
            holdings = float(
                pd.to_numeric(row["holdings_value"], errors="coerce")
            )
            allowed = tolerance * max(1.0, abs(nav))
            if abs(nav - cash - holdings) > allowed:
                issues.append(f"ledger_nav_mismatch:{date:%Y-%m-%d}")
            gross = float(weights.loc[date].sum())
            ledger_gross = holdings / nav if nav > 0 else 0.0
            if abs(gross - ledger_gross) > tolerance:
                issues.append(
                    f"ledger_gross_exposure_mismatch:{date:%Y-%m-%d}"
                )
    if "nav" in indexed.columns and common:
        nav = pd.to_numeric(indexed.loc[common, "nav"], errors="coerce")
        if nav.isna().any() or (nav <= 0).any():
            issues.append("ledger_nav_invalid")
        else:
            ledger_returns = nav.pct_change().fillna(0.0)
            for date in common:
                if (
                    abs(
                        float(ledger_returns.loc[date])
                        - float(returns.loc[date])
                    )
                    > tolerance
                ):
                    issues.append(
                        f"ledger_return_mismatch:{date:%Y-%m-%d}"
                    )
    return metrics, list(dict.fromkeys(issues))


def _daily_evidence(
    weights: pd.DataFrame,
    returns: pd.Series,
    turnover: pd.Series,
    cost: pd.Series,
    industries: pd.DataFrame,
    ledger_metrics: dict[pd.Timestamp, dict[str, float]],
    *,
    run_id: str,
    policy: RiskXRayPolicy,
) -> pd.DataFrame:
    industry_by_date = {
        date: group.copy()
        for date, group in industries.groupby("date", sort=True)
    }
    nav = (1.0 + returns).cumprod()
    drawdown = nav / nav.cummax() - 1.0
    rolling_vol = returns.rolling(20, min_periods=2).std() * np.sqrt(
        _TRADING_DAYS
    )
    rows: list[dict[str, Any]] = []
    for date in weights.index:
        vector = weights.loc[date]
        positive = vector[vector > policy.tolerance].sort_values(
            ascending=False, kind="stable"
        )
        gross = float(positive.sum())
        normalized = positive / gross if gross > policy.tolerance else positive
        hhi = float((normalized**2).sum()) if len(normalized) else 0.0
        date_text = date.strftime("%Y-%m-%d")
        industry_day = industry_by_date.get(date_text, pd.DataFrame())
        if industry_day.empty:
            max_industry = 0.0
            max_industry_name = ""
            unknown_weight = 0.0
        else:
            ordered = industry_day.sort_values(
                ["weight", "industry"],
                ascending=[False, True],
                kind="stable",
            )
            max_industry = float(ordered.iloc[0]["weight"])
            max_industry_name = str(ordered.iloc[0]["industry"])
            unknown_weight = float(
                industry_day.loc[
                    industry_day["is_unknown"], "weight"
                ].sum()
            )
        execution = ledger_metrics.get(date, {})
        row = {
            "schema_version": RISK_XRAY_SCHEMA_VERSION,
            "run_id": run_id,
            "date": date_text,
            "portfolio_return": float(returns.loc[date]),
            "nav_index": float(nav.loc[date]),
            "drawdown": float(drawdown.loc[date]),
            "rolling_20d_volatility": float(rolling_vol.loc[date]),
            "gross_exposure": gross,
            "net_exposure": gross,
            "cash_weight": 1.0 - gross,
            "n_holdings": int(len(positive)),
            "largest_position": str(positive.index[0]) if len(positive) else "",
            "max_single_weight": (
                float(positive.iloc[0]) if len(positive) else 0.0
            ),
            "top_n_concentration": float(
                positive.head(policy.concentration_top_n).sum()
            ),
            "hhi": hhi,
            "effective_n": 1.0 / hhi if hhi > policy.tolerance else 0.0,
            "largest_industry": max_industry_name,
            "max_industry_weight": max_industry,
            "unknown_industry_weight": unknown_weight,
            "turnover": float(turnover.loc[date]),
            "cost_rate": float(cost.loc[date]),
            "blocked_orders": execution.get("blocked_orders", np.nan),
            "stale_price_holdings": execution.get(
                "stale_price_holdings", np.nan
            ),
            "trade_cost_amount": execution.get("trade_cost_amount", np.nan),
            "conservation_error": execution.get(
                "conservation_error", np.nan
            ),
        }
        row["snapshot_sha256"] = _sha256(row)
        rows.append(row)
    return pd.DataFrame(rows)


def _breaches(
    weights: pd.DataFrame,
    industries: pd.DataFrame,
    *,
    run_id: str,
    limits: RiskLimits,
    tolerance: float,
) -> pd.DataFrame:
    limit_values = _limits_dict(limits)
    industry_by_date = {
        date: group.copy()
        for date, group in industries.groupby("date", sort=True)
    }
    rows: list[dict[str, Any]] = []

    def add(
        date: str,
        scope: str,
        key: str,
        metric: str,
        value: float,
        limit: float,
        direction: str,
    ) -> None:
        excess = value - limit if direction == "above_max" else limit - value
        breach_codes = {
            "single_weight": "SINGLE_WEIGHT_LIMIT_BREACH",
            "industry_weight": "INDUSTRY_WEIGHT_LIMIT_BREACH",
            "gross_leverage": "GROSS_LEVERAGE_LIMIT_BREACH",
            "n_holdings": "MIN_HOLDINGS_LIMIT_BREACH",
        }
        rows.append(
            {
                "schema_version": RISK_XRAY_SCHEMA_VERSION,
                "run_id": run_id,
                "date": date,
                "breach_code": breach_codes[metric],
                "scope": scope,
                "key": key,
                "metric": metric,
                "value": float(value),
                "limit": float(limit),
                "direction": direction,
                "excess": float(excess),
            }
        )

    seen_exposure = False
    for date in weights.index:
        date_text = date.strftime("%Y-%m-%d")
        vector = weights.loc[date]
        positive = vector[vector > tolerance]
        gross = float(positive.sum())
        for code, value in positive.items():
            if value > limit_values["max_single_weight"] + tolerance:
                add(
                    date_text,
                    "position",
                    str(code),
                    "single_weight",
                    float(value),
                    limit_values["max_single_weight"],
                    "above_max",
                )
        industry_day = industry_by_date.get(date_text, pd.DataFrame())
        for row in industry_day.itertuples(index=False):
            if float(row.weight) > (
                limit_values["max_industry_weight"] + tolerance
            ):
                add(
                    date_text,
                    "industry",
                    str(row.industry),
                    "industry_weight",
                    float(row.weight),
                    limit_values["max_industry_weight"],
                    "above_max",
                )
        if gross > limit_values["gross_leverage"] + tolerance:
            add(
                date_text,
                "portfolio",
                "portfolio",
                "gross_leverage",
                gross,
                limit_values["gross_leverage"],
                "above_max",
            )
        n_holdings = int(len(positive))
        if (
            (gross > tolerance or seen_exposure)
            and n_holdings < limit_values["min_holdings"]
        ):
            add(
                date_text,
                "portfolio",
                "portfolio",
                "n_holdings",
                float(n_holdings),
                float(limit_values["min_holdings"]),
                "below_min",
            )
        if gross > tolerance:
            seen_exposure = True
    columns = [
        "schema_version",
        "run_id",
        "date",
        "breach_code",
        "scope",
        "key",
        "metric",
        "value",
        "limit",
        "direction",
        "excess",
    ]
    return pd.DataFrame(rows, columns=columns).sort_values(
        ["date", "scope", "key"], ignore_index=True
    )


def _stress_scenarios(
    weights: pd.DataFrame,
    industries: pd.DataFrame,
    *,
    run_id: str,
    policy: RiskXRayPolicy,
) -> pd.DataFrame:
    columns = [
        "schema_version",
        "run_id",
        "date",
        "scenario",
        "subject",
        "shock",
        "exposure",
        "projected_return",
        "assumption",
        "scenario_sha256",
    ]
    if weights.empty:
        return pd.DataFrame(columns=columns)
    date = weights.index[-1]
    date_text = date.strftime("%Y-%m-%d")
    vector = weights.loc[date]
    positive = vector[vector > policy.tolerance].sort_values(
        ascending=False, kind="stable"
    )
    gross = float(positive.sum())
    largest_code = str(positive.index[0]) if len(positive) else "cash"
    largest_weight = float(positive.iloc[0]) if len(positive) else 0.0
    industry_day = industries[industries["date"] == date_text].sort_values(
        ["weight", "industry"],
        ascending=[False, True],
        kind="stable",
    )
    if industry_day.empty:
        industry_name, industry_weight = "unavailable", 0.0
    else:
        industry_name = str(industry_day.iloc[0]["industry"])
        industry_weight = float(industry_day.iloc[0]["weight"])
    scenarios = [
        (
            "market_shock",
            "portfolio",
            policy.market_shock,
            gross,
            "all_long_positions_receive_same_return_shock",
        ),
        (
            "top_industry_shock",
            industry_name,
            policy.industry_shock,
            industry_weight,
            "largest_industry_only_receives_return_shock",
        ),
        (
            "largest_position_shock",
            largest_code,
            policy.single_name_shock,
            largest_weight,
            "largest_position_only_receives_return_shock",
        ),
    ]
    rows = []
    for scenario, subject, shock, exposure, assumption in scenarios:
        row = {
            "schema_version": RISK_XRAY_SCHEMA_VERSION,
            "run_id": run_id,
            "date": date_text,
            "scenario": scenario,
            "subject": subject,
            "shock": float(shock),
            "exposure": float(exposure),
            "projected_return": float(shock) * float(exposure),
            "assumption": assumption,
        }
        row["scenario_sha256"] = _sha256(row)
        rows.append(row)
    return pd.DataFrame(rows, columns=columns)


def _summary(
    returns: pd.Series,
    turnover: pd.Series,
    cost: pd.Series,
    daily: pd.DataFrame,
    breaches: pd.DataFrame,
    *,
    var_confidence: float,
) -> dict[str, Any]:
    if len(returns):
        nav = (1.0 + returns).cumprod()
        drawdown = nav / nav.cummax() - 1.0
        annualized_volatility = float(
            returns.std() * np.sqrt(_TRADING_DAYS)
        )
        max_drawdown = float(drawdown.min())
        quantile = float(returns.quantile(1.0 - var_confidence))
    else:
        annualized_volatility = 0.0
        max_drawdown = 0.0
        quantile = 0.0
    return_values = returns.to_numpy(dtype=float)
    confidence_tail = (
        return_values[return_values <= quantile] if len(return_values) else []
    )
    var_loss = max(0.0, -quantile)
    cvar_loss = (
        max(0.0, -float(np.mean(confidence_tail)))
        if len(confidence_tail)
        else var_loss
    )
    return {
        "n_return_days": int(len(returns)),
        "annualized_volatility": annualized_volatility,
        "max_drawdown": max_drawdown,
        "historical_var_loss": var_loss,
        "historical_cvar_loss": cvar_loss,
        "worst_day_return": (
            float(returns.min()) if len(returns) else 0.0
        ),
        "total_turnover": float(turnover.sum()),
        "annualized_turnover": (
            float(turnover.mean() * _TRADING_DAYS)
            if len(turnover)
            else 0.0
        ),
        "total_cost": float(cost.sum()),
        "average_gross_exposure": (
            float(daily["gross_exposure"].mean()) if len(daily) else 0.0
        ),
        "max_single_weight": (
            float(daily["max_single_weight"].max()) if len(daily) else 0.0
        ),
        "max_industry_weight": (
            float(daily["max_industry_weight"].max()) if len(daily) else 0.0
        ),
        "max_top_n_concentration": (
            float(daily["top_n_concentration"].max()) if len(daily) else 0.0
        ),
        "breach_count": int(len(breaches)),
        "breach_days": (
            int(breaches["date"].nunique()) if len(breaches) else 0
        ),
        "blocked_orders": (
            int(daily["blocked_orders"].fillna(0).sum()) if len(daily) else 0
        ),
        "max_stale_price_holdings": (
            int(daily["stale_price_holdings"].fillna(0).max())
            if len(daily)
            else 0
        ),
    }


def analyze_risk_xray(
    weights: pd.DataFrame,
    daily_returns: pd.Series,
    prices: pd.DataFrame,
    *,
    turnover: pd.Series | None,
    cost: pd.Series | None,
    ledger: pd.DataFrame | None,
    limits: RiskLimits,
    policy: RiskXRayPolicy,
    run_id: str,
    trades: pd.DataFrame | None = None,
    validity_issues: Iterable[str] = (),
) -> RiskXRayResult:
    """生成实际组合风险 X-Ray；不优化组合，也不改变任何正式限额。"""
    if not str(run_id).strip():
        raise ValueError("run_id 不能为空")
    if not isinstance(policy, RiskXRayPolicy):
        raise TypeError("policy 必须是 RiskXRayPolicy")
    if not isinstance(limits, RiskLimits):
        raise TypeError("limits 必须是 RiskLimits")
    _limits_dict(limits)

    weight_frame = _normalise_weights(
        weights, tolerance=policy.tolerance
    )
    dates = pd.DatetimeIndex(weight_frame.index)
    returns = _normalise_series(
        daily_returns,
        label="daily_returns",
        dates=dates,
        required=True,
    )
    turnover_series = _normalise_series(
        turnover,
        label="turnover",
        dates=dates,
        required=False,
    )
    cost_series = _normalise_series(
        cost,
        label="cost",
        dates=dates,
        required=False,
    )
    price_frame = _normalise_prices(prices)
    ledger_frame = _normalise_ledger(ledger)
    trade_frame, trade_evidence = _normalise_trades(trades)
    positions, industries, metadata_issues = _industry_evidence(
        weight_frame,
        price_frame,
        run_id=str(run_id),
        tolerance=policy.tolerance,
    )
    execution_evidence = (
        "detailed_trades_and_ledger"
        if trade_evidence == "detailed" and not ledger_frame.empty
        else "aggregate_trades"
        if trade_evidence == "aggregate"
        else "ledger_only"
        if not ledger_frame.empty
        else "aggregate_weights"
    )
    ledger_metrics, ledger_issues = _ledger_metrics(
        ledger_frame,
        weights=weight_frame,
        returns=returns,
        turnover=turnover_series,
        tolerance=policy.tolerance,
    )
    trade_issues = _trade_ledger_issues(
        trade_frame,
        trade_evidence,
        ledger_frame,
        tolerance=policy.tolerance,
    )
    daily = _daily_evidence(
        weight_frame,
        returns,
        turnover_series,
        cost_series,
        industries,
        ledger_metrics,
        run_id=str(run_id),
        policy=policy,
    )
    breaches = _breaches(
        weight_frame,
        industries,
        run_id=str(run_id),
        limits=limits,
        tolerance=policy.tolerance,
    )
    stress = _stress_scenarios(
        weight_frame,
        industries,
        run_id=str(run_id),
        policy=policy,
    )
    summary = _summary(
        returns,
        turnover_series,
        cost_series,
        daily,
        breaches,
        var_confidence=policy.var_confidence,
    )

    invalid_issues = list(
        dict.fromkeys(
            [
                *[
                    str(issue)
                    for issue in validity_issues
                    if str(issue).strip()
                ],
                *metadata_issues,
                *ledger_issues,
                *trade_issues,
            ]
        )
    )
    if len(daily) and (
        float(daily["unknown_industry_weight"].max())
        > policy.max_unknown_industry_weight + policy.tolerance
    ):
        invalid_issues.append("unknown_industry_weight_above_contract")
    invalid_issues = list(dict.fromkeys(invalid_issues))
    insufficient_issues: list[str] = []
    if len(returns) < policy.min_return_days:
        insufficient_issues.append("min_return_days")
    if trade_evidence == "aggregate":
        insufficient_issues.append("execution_evidence_insufficient")
    if not len(weight_frame):
        insufficient_issues.append("no_weight_dates")
    issues = tuple(dict.fromkeys([*invalid_issues, *insufficient_issues]))
    if invalid_issues:
        overall_state = "invalid"
    elif insufficient_issues:
        overall_state = "insufficient_data"
    else:
        overall_state = "complete"
    risk_state = (
        "breached"
        if len(breaches)
        else "within_limits"
        if len(weight_frame)
        else "unknown"
    )
    return RiskXRayResult(
        positions=positions,
        daily=daily,
        industries=industries,
        breaches=breaches,
        stress=stress,
        summary=summary,
        policy=policy,
        limits=limits,
        run_id=str(run_id),
        execution_evidence=execution_evidence,
        overall_state=overall_state,
        risk_state=risk_state,
        validity_issues=issues,
    )


__all__ = [
    "RISK_XRAY_SCHEMA_VERSION",
    "RiskXRayPolicy",
    "RiskXRayResult",
    "analyze_risk_xray",
]
