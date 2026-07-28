"""调仓决策、执行结果与资金账本之间的可复核旁路证据。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


REBALANCE_NOTES_SCHEMA_VERSION = 1
DETAILED_TRADE_COLUMNS = {
    "signal_date", "execute_date", "code", "side", "status",
    "shares", "requested_shares",
}
BLOCK_EXECUTION_CODES = {
    "limit_up": "BLOCKED_LIMIT_UP",
    "limit_down": "BLOCKED_LIMIT_DOWN",
    "suspended_or_restricted": "BLOCKED_SUSPENDED_OR_RESTRICTED",
    "data_error": "BLOCKED_DATA_ERROR",
    "source_conflict": "BLOCKED_SOURCE_CONFLICT",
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


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {str(key): _clean(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return _clean(value)


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def _date_text(value: Any, *, field: str) -> str:
    try:
        return pd.Timestamp(value).normalize().strftime("%Y-%m-%d")
    except Exception as exc:
        raise ValueError(f"{field} 不是有效日期: {value}") from exc


def _number(value: Any, default: float = 0.0) -> float:
    parsed = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    return float(parsed) if pd.notna(parsed) else default


def _bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value) if pd.notna(value) else False


@dataclass
class RebalanceNotesResult:
    """只读调仓证据；不会修改正式策略、目标权重或风险限制。"""

    notes: pd.DataFrame
    events: pd.DataFrame
    run_id: str
    rebalance_mode: str
    n_holdings: int
    hold_buffer: int
    evidence_level: str
    overall_state: str
    validity_issues: tuple[str, ...]
    conservation_tolerance: float
    auto_modify_strategy: bool = False
    artifact_records: tuple[dict[str, Any], ...] = ()

    def require_valid(self) -> None:
        if self.overall_state == "invalid":
            detail = "; ".join(self.validity_issues[:5])
            raise ValueError(f"Rebalance Notes 无效，拒绝继续: {detail}")

    def report(self) -> dict[str, Any]:
        payload = {
            "schema_version": REBALANCE_NOTES_SCHEMA_VERSION,
            "run_id": self.run_id,
            "rebalance_mode": self.rebalance_mode,
            "n_holdings": self.n_holdings,
            "hold_buffer": self.hold_buffer,
            "evidence_level": self.evidence_level,
            "overall_state": self.overall_state,
            "validity_issues": list(self.validity_issues),
            "conservation_tolerance": self.conservation_tolerance,
            "auto_modify_strategy": False,
            "artifact_records": list(self.artifact_records),
            "events": _records(self.events),
        }
        payload["report_sha256"] = _sha256(payload)
        return payload

    def _markdown(self) -> str:
        lines = [
            "# Rebalance Notes", "",
            f"- Run ID: `{self.run_id}`",
            f"- 状态: `{self.overall_state}`",
            f"- 证据层级: `{self.evidence_level}`",
            "- 自动修改策略: `false`", "",
        ]
        for event in self.events.itertuples(index=False):
            lines.extend([
                f"## {event.signal_date} → {event.execute_date}", "",
                (
                    f"状态 `{event.state}`；目标 {event.n_target_codes}，"
                    f"进入 {event.n_enter}，保留 {event.n_retain}，"
                    f"退出 {event.n_exit}，成交 {event.n_filled}，"
                    f"阻塞 {event.n_blocked}。"
                ), "",
                (
                    f"换手率 {event.turnover:.6f}；交易成本 "
                    f"{event.trade_cost:.6f}；资金守恒误差 "
                    f"{event.conservation_error:.12g}。"
                ), "",
            ])
            if event.issues:
                lines.extend([f"问题：`{event.issues}`", ""])
        return "\n".join(lines).rstrip() + "\n"

    def write(self, output_dir: str | Path) -> list[Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        notes_path = target / "rebalance_notes.csv"
        events_path = target / "rebalance_events.csv"
        markdown_path = target / "rebalance_notes.md"
        report_path = target / "rebalance_notes_report.json"
        _atomic_write_csv(notes_path, self.notes)
        _atomic_write_csv(events_path, self.events)
        _atomic_write_text(markdown_path, self._markdown())
        records = []
        for path in (notes_path, events_path, markdown_path):
            records.append({
                "name": path.name,
                "sha256": _file_sha256(path),
                "size_bytes": path.stat().st_size,
            })
        self.artifact_records = tuple(records)
        _atomic_write_text(
            report_path,
            json.dumps(
                self.report(), ensure_ascii=False, indent=2, sort_keys=True,
                allow_nan=False,
            ) + "\n",
        )
        return [notes_path, events_path, report_path, markdown_path]


def _normalise_targets(target_weights: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(target_weights, pd.DataFrame):
        raise TypeError("target_weights 必须是 DataFrame")
    required = {"date", "code", "weight"}
    missing = sorted(required - set(target_weights.columns))
    if missing and not target_weights.empty:
        raise ValueError("target_weights 缺少列: " + ", ".join(missing))
    frame = target_weights.copy()
    for column in missing:
        frame[column] = pd.Series(dtype="object")
    frame["code"] = frame["code"].astype(str)
    frame["weight"] = pd.to_numeric(frame["weight"], errors="raise")
    if frame["weight"].isna().any() or (frame["weight"] < 0).any():
        raise ValueError("target_weights.weight 必须非负且完整")
    if "signal_date" in frame.columns:
        frame["signal_date"] = frame["signal_date"].map(
            lambda value: _date_text(value, field="target.signal_date")
        )
        frame["execute_date"] = frame["date"].map(
            lambda value: _date_text(value, field="target.date")
        )
    else:
        frame["signal_date"] = frame["date"].map(
            lambda value: _date_text(value, field="target.date")
        )
        frame["execute_date"] = ""
    duplicated = frame.duplicated(["signal_date", "code"], keep=False)
    if duplicated.any():
        raise ValueError(
            "target_weights 存在重复 signal_date+code: "
            f"{int(duplicated.sum())} 行"
        )
    return frame.sort_values(["signal_date", "code"]).reset_index(drop=True)


def _normalise_trades(trades: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    if not isinstance(trades, pd.DataFrame):
        raise TypeError("trades 必须是 DataFrame")
    frame = trades.copy()
    evidence = (
        "detailed" if DETAILED_TRADE_COLUMNS.issubset(frame.columns)
        else "aggregate"
    )
    if frame.empty:
        return frame, evidence
    missing = sorted({"signal_date", "execute_date"} - set(frame.columns))
    if missing:
        raise ValueError("trades 缺少列: " + ", ".join(missing))
    for column in ("signal_date", "execute_date"):
        frame[column] = frame[column].map(
            lambda value, field=column: _date_text(
                value, field=f"trades.{field}"
            )
        )
    if evidence == "detailed":
        frame["code"] = frame["code"].astype(str)
        duplicated = frame.duplicated(
            ["signal_date", "execute_date", "code"], keep=False
        )
        if duplicated.any():
            raise ValueError(
                "trades 存在重复 signal_date+execute_date+code: "
                f"{int(duplicated.sum())} 行"
            )
    sort_columns = ["signal_date", "execute_date"]
    if evidence == "detailed":
        sort_columns.append("code")
    return frame.sort_values(sort_columns).reset_index(drop=True), evidence


def _normalise_ledger(ledger: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(ledger, pd.DataFrame):
        raise TypeError("ledger 必须是 DataFrame")
    frame = ledger.copy()
    if frame.empty:
        return frame
    if "date" not in frame.columns:
        raise ValueError("ledger 缺少列: date")
    frame["date"] = frame["date"].map(
        lambda value: _date_text(value, field="ledger.date")
    )
    if frame["date"].duplicated().any():
        raise ValueError("ledger 存在重复 date")
    return frame.sort_values("date").reset_index(drop=True)


def _decision_code(row: pd.Series, *, n_holdings: int) -> str:
    if not _bool(row.get("was_held", False)):
        return "ENTER_TOP_N"
    rank = _number(row.get("rank"), default=float("inf"))
    return "RETAIN_TOP_N" if rank <= n_holdings else "RETAIN_BUFFER"


def _execution_code(row: pd.Series) -> str:
    status = str(row.get("status", "")).strip().lower()
    if status == "filled":
        return "FILLED"
    reason = str(row.get("block_reason", "") or "").strip()
    if status == "blocked":
        return BLOCK_EXECUTION_CODES.get(reason, "BLOCKED_OTHER")
    return "INVALID_STATUS"


def _target_execute_dates(
    targets: pd.DataFrame, trades: pd.DataFrame, ledger: pd.DataFrame
) -> pd.DataFrame:
    result = targets.copy()
    mapping: dict[str, str] = {}
    if not trades.empty:
        pairs = trades[["signal_date", "execute_date"]].drop_duplicates()
        counts = pairs.groupby("signal_date")["execute_date"].nunique()
        ambiguous = counts[counts > 1]
        if len(ambiguous):
            raise ValueError(
                "同一 signal_date 对应多个 execute_date: "
                + ", ".join(ambiguous.index.astype(str))
            )
        mapping = pairs.set_index("signal_date")["execute_date"].to_dict()
    ledger_dates = sorted(ledger["date"].unique()) if not ledger.empty else []
    for signal_date in result.loc[result["execute_date"].eq(""), "signal_date"].unique():
        if signal_date in mapping:
            continue
        following = [date for date in ledger_dates if date > signal_date]
        if following:
            mapping[signal_date] = following[0]
    missing = result["execute_date"].eq("")
    result.loc[missing, "execute_date"] = result.loc[
        missing, "signal_date"
    ].map(mapping).fillna("")
    return result


def _note_row(
    *, run_id: str, signal_date: str, execute_date: str, code: str,
    target: pd.Series | None, trade: pd.Series | None, n_holdings: int,
    evidence_level: str, deferred_capacity: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    issues: list[str] = []
    if target is None:
        decision_code = "EXIT_NOT_SELECTED"
        decision_action = "exit"
        reason = "目标名单外旧仓退出；上游尚未提供结构化淘汰原因"
        weight, was_held, rank, score = 0.0, True, np.nan, np.nan
    else:
        decision_code = _decision_code(target, n_holdings=n_holdings)
        was_held = _bool(target.get("was_held", False))
        decision_action = "retain" if was_held else "enter"
        reason = str(target.get("reason", "") or "")
        weight = _number(target.get("weight"))
        rank = _number(target.get("rank"), default=np.nan)
        score = _number(target.get("score"), default=np.nan)

    if evidence_level == "aggregate":
        execution_code, execution_status = "UNOBSERVED", "unobserved"
        reconciliation_state = "insufficient_data"
    elif trade is None:
        if target is not None and was_held:
            execution_code, execution_status = "NO_CHANGE", "no_change"
            reconciliation_state = "complete"
        elif target is not None and deferred_capacity:
            execution_code, execution_status = "DEFERRED_CAPACITY", "deferred"
            reconciliation_state = "complete"
        else:
            execution_code, execution_status = "UNRECONCILED", "missing"
            reconciliation_state = "invalid"
            issues.append(f"target_without_execution:{code}")
    else:
        execution_code = _execution_code(trade)
        execution_status = str(trade.get("status", "")).strip().lower()
        reconciliation_state = (
            "complete" if execution_code != "INVALID_STATUS" else "invalid"
        )
        if execution_status == "blocked":
            reason_text = str(trade.get("block_reason", "") or "").strip()
            if not reason_text:
                reconciliation_state = "invalid"
                issues.append(f"blocked_trade_missing_reason:{code}")
            if (
                abs(_number(trade.get("shares"))) > 1e-12
                or abs(_number(trade.get("amount"))) > 1e-12
            ):
                reconciliation_state = "invalid"
                issues.append(f"blocked_trade_has_fill:{code}")
        elif execution_status != "filled":
            issues.append(f"invalid_trade_status:{code}")
        side = str(trade.get("side", "")).strip().lower()
        if side not in {"buy", "sell"}:
            reconciliation_state = "invalid"
            issues.append(f"invalid_trade_side:{code}")
        elif target is not None and was_held:
            decision_action = "rebalance_up" if side == "buy" else "rebalance_down"

    identity = {
        "run_id": run_id, "signal_date": signal_date,
        "execute_date": execute_date, "code": code,
        "decision_code": decision_code, "execution_code": execution_code,
    }
    return {
        "schema_version": REBALANCE_NOTES_SCHEMA_VERSION,
        "run_id": run_id,
        "note_id": _sha256(identity),
        "signal_date": signal_date,
        "execute_date": execute_date,
        "code": code,
        "decision_action": decision_action,
        "decision_code": decision_code,
        "decision_reason": reason,
        "target_weight": weight,
        "was_held": was_held,
        "rank": rank,
        "score": score,
        "requested_side": str(trade.get("side", "")) if trade is not None else "",
        "requested_shares": (
            _number(trade.get("requested_shares")) if trade is not None else 0.0
        ),
        "filled_shares": (
            _number(trade.get("shares")) if trade is not None else 0.0
        ),
        "requested_amount": (
            _number(trade.get("requested_amount")) if trade is not None else 0.0
        ),
        "filled_amount": (
            _number(trade.get("amount")) if trade is not None else 0.0
        ),
        "execution_code": execution_code,
        "execution_status": execution_status,
        "block_reason": (
            str(trade.get("block_reason", "") or "") if trade is not None else ""
        ),
        "price_source": (
            str(trade.get("price_source", "") or "") if trade is not None else ""
        ),
        "open_verified": (
            _bool(trade.get("open_verified", False)) if trade is not None else False
        ),
        "reconciliation_state": reconciliation_state,
    }, issues


def _ledger_issues(
    *, execute_date: str, event_trades: pd.DataFrame,
    ledger: pd.DataFrame, tolerance: float,
) -> tuple[list[str], dict[str, float]]:
    issues: list[str] = []
    values = {
        "turnover": 0.0, "trade_cost": 0.0,
        "blocked_orders": 0, "conservation_error": 0.0,
    }
    row = ledger[ledger["date"] == execute_date]
    if row.empty:
        return [f"ledger_missing:{execute_date}"], values
    ledger_row = row.iloc[0]
    trade_cost = (
        float(pd.to_numeric(event_trades["cost"], errors="coerce").fillna(0).sum())
        if "cost" in event_trades else 0.0
    )
    blocked = (
        int(event_trades["status"].astype(str).str.lower().eq("blocked").sum())
        if "status" in event_trades else 0
    )
    values.update({
        "turnover": _number(ledger_row.get("turnover")),
        "trade_cost": _number(ledger_row.get("trade_cost")),
        "blocked_orders": int(_number(ledger_row.get("blocked_orders"))),
        "conservation_error": _number(ledger_row.get("conservation_error")),
    })
    if abs(values["trade_cost"] - trade_cost) > tolerance * max(1.0, abs(trade_cost)):
        issues.append(f"ledger_trade_cost_mismatch:{execute_date}")
    if values["blocked_orders"] != blocked:
        issues.append(f"ledger_blocked_orders_mismatch:{execute_date}")
    if {"nav", "cash", "holdings_value"}.issubset(ledger.columns):
        equation_error = (
            _number(ledger_row.get("nav"))
            - _number(ledger_row.get("cash"))
            - _number(ledger_row.get("holdings_value"))
        )
        if abs(equation_error) > tolerance * max(
            1.0, abs(_number(ledger_row.get("nav")))
        ):
            issues.append(f"ledger_nav_mismatch:{execute_date}")
    if abs(values["conservation_error"]) > tolerance * max(
        1.0, abs(_number(ledger_row.get("nav"), default=1.0))
    ):
        issues.append(f"conservation_error:{execute_date}")
    if "turnover" in ledger.columns and "portfolio_turnover" in event_trades:
        observed = pd.to_numeric(
            event_trades["portfolio_turnover"], errors="coerce"
        ).dropna()
        if len(observed) and (
            observed.nunique() != 1
            or abs(values["turnover"] - float(observed.iloc[0])) > tolerance
        ):
            issues.append(f"ledger_turnover_mismatch:{execute_date}")
    return issues, values


def build_rebalance_notes(
    target_weights: pd.DataFrame,
    trades: pd.DataFrame,
    ledger: pd.DataFrame,
    *,
    run_id: str,
    rebalance_mode: str,
    n_holdings: int,
    hold_buffer: int = 0,
    conservation_tolerance: float = 1e-8,
) -> RebalanceNotesResult:
    """构建决策—执行—账本闭环；只生成审计证据，不改变输入。"""
    if not str(run_id).strip():
        raise ValueError("run_id 不能为空")
    if int(n_holdings) <= 0:
        raise ValueError("n_holdings 必须为正整数")
    if int(hold_buffer) < 0:
        raise ValueError("hold_buffer 不能为负数")
    if float(conservation_tolerance) <= 0:
        raise ValueError("conservation_tolerance 必须为正数")

    targets = _normalise_targets(target_weights)
    trade_frame, detected_evidence = _normalise_trades(trades)
    ledger_frame = _normalise_ledger(ledger)
    evidence_level = (
        "detailed"
        if detected_evidence == "detailed"
        or (trade_frame.empty and str(rebalance_mode) == "hold_review")
        else "aggregate"
    )
    targets = _target_execute_dates(targets, trade_frame, ledger_frame)
    event_keys: set[tuple[str, str]] = {
        (str(row.signal_date), str(row.execute_date))
        for row in targets.itertuples(index=False)
    }
    if not trade_frame.empty:
        event_keys.update(
            (str(row.signal_date), str(row.execute_date))
            for row in trade_frame[
                ["signal_date", "execute_date"]
            ].drop_duplicates().itertuples(index=False)
        )

    note_rows: list[dict[str, Any]] = []
    event_rows: list[dict[str, Any]] = []
    all_issues: list[str] = []
    for signal_date, execute_date in sorted(event_keys):
        event_targets = targets[
            (targets["signal_date"] == signal_date)
            & (targets["execute_date"] == execute_date)
        ]
        event_trades = (
            trade_frame[
                (trade_frame["signal_date"] == signal_date)
                & (trade_frame["execute_date"] == execute_date)
            ] if not trade_frame.empty else trade_frame
        )
        target_by_code = {
            str(row["code"]): row for _, row in event_targets.iterrows()
        }
        trade_by_code = (
            {str(row["code"]): row for _, row in event_trades.iterrows()}
            if evidence_level == "detailed" else {}
        )
        event_notes: list[dict[str, Any]] = []
        event_issues: list[str] = []
        blocked_exit_present = any(
            str(row.get("status", "")).lower() == "blocked"
            and str(row.get("side", "")).lower() == "sell"
            and code not in target_by_code
            for code, row in trade_by_code.items()
        )
        for code in sorted(set(target_by_code) | set(trade_by_code)):
            target_row = target_by_code.get(code)
            note, issues = _note_row(
                run_id=str(run_id), signal_date=signal_date,
                execute_date=execute_date, code=code,
                target=target_row, trade=trade_by_code.get(code),
                n_holdings=int(n_holdings), evidence_level=evidence_level,
                deferred_capacity=(
                    blocked_exit_present
                    and target_row is not None
                    and not _bool(target_row.get("was_held", False))
                    and code not in trade_by_code
                ),
            )
            event_notes.append(note)
            event_issues.extend(issues)

        ledger_values = {
            "turnover": 0.0, "trade_cost": 0.0,
            "blocked_orders": 0, "conservation_error": 0.0,
        }
        if evidence_level == "detailed":
            ledger_problems, ledger_values = _ledger_issues(
                execute_date=execute_date, event_trades=event_trades,
                ledger=ledger_frame, tolerance=float(conservation_tolerance),
            )
            event_issues.extend(ledger_problems)
        elif not event_trades.empty:
            row = event_trades.iloc[0]
            ledger_values["turnover"] = _number(row.get("turnover"))
            ledger_values["trade_cost"] = _number(row.get("cost"))
            ledger_values["blocked_orders"] = int(_number(row.get("blocked_count")))

        event_issues = list(dict.fromkeys(event_issues))
        state = (
            "invalid" if event_issues
            else "insufficient_data"
            if evidence_level == "aggregate" or not execute_date
            else "complete"
        )
        target_sum = float(event_targets["weight"].sum())
        if target_sum > 1.0 + float(conservation_tolerance):
            event_issues.append(f"target_weight_sum_above_one:{signal_date}")
            state = "invalid"
        counts = pd.DataFrame(event_notes)
        count = (
            lambda column, value: int(counts[column].eq(value).sum())
            if not counts.empty else 0
        )
        event_payload = {
            "schema_version": REBALANCE_NOTES_SCHEMA_VERSION,
            "run_id": str(run_id),
            "signal_date": signal_date,
            "execute_date": execute_date,
            "rebalance_mode": str(rebalance_mode),
            "evidence_level": evidence_level,
            "n_target_codes": int(len(event_targets)),
            "n_notes": int(len(event_notes)),
            "n_enter": count("decision_action", "enter"),
            "n_retain": count("decision_action", "retain"),
            "n_exit": count("decision_action", "exit"),
            "n_rebalance": (
                int(counts["decision_action"].isin(
                    ["rebalance_up", "rebalance_down"]
                ).sum()) if not counts.empty else 0
            ),
            "n_filled": count("execution_code", "FILLED"),
            "n_blocked": (
                int(counts["execution_code"].astype(str).str.startswith(
                    "BLOCKED_"
                ).sum()) if not counts.empty else 0
            ),
            "n_no_change": count("execution_code", "NO_CHANGE"),
            "target_weight_sum": target_sum,
            "turnover": float(ledger_values["turnover"]),
            "trade_cost": float(ledger_values["trade_cost"]),
            "blocked_orders": int(ledger_values["blocked_orders"]),
            "conservation_error": float(ledger_values["conservation_error"]),
            "state": state,
            "issues": ";".join(event_issues),
        }
        event_payload["event_id"] = _sha256({
            "run_id": run_id, "signal_date": signal_date,
            "execute_date": execute_date,
        })
        event_payload["event_sha256"] = _sha256({
            **event_payload, "notes": event_notes,
        })
        note_rows.extend(event_notes)
        event_rows.append(event_payload)
        all_issues.extend(event_issues)

    notes_frame = pd.DataFrame(note_rows)
    events_frame = pd.DataFrame(event_rows)
    all_issues = list(dict.fromkeys(all_issues))
    if all_issues:
        overall_state = "invalid"
    elif evidence_level == "aggregate" or (
        not events_frame.empty
        and events_frame["state"].eq("insufficient_data").any()
    ):
        overall_state = "insufficient_data"
    else:
        overall_state = "complete"
    return RebalanceNotesResult(
        notes=notes_frame, events=events_frame, run_id=str(run_id),
        rebalance_mode=str(rebalance_mode), n_holdings=int(n_holdings),
        hold_buffer=int(hold_buffer), evidence_level=evidence_level,
        overall_state=overall_state, validity_issues=tuple(all_issues),
        conservation_tolerance=float(conservation_tolerance),
    )


__all__ = [
    "REBALANCE_NOTES_SCHEMA_VERSION",
    "RebalanceNotesResult",
    "build_rebalance_notes",
]
