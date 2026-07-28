"""交易日运行安全：配置契约、运行身份、锁、日期契约与原子落盘。"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator

import pandas as pd

from quant.ops.alerts import get_webhook_url, send_webhook_detail


class RunSafetyError(RuntimeError):
    """运行安全契约不满足。"""


@dataclass(frozen=True)
class RunContext:
    run_id: str
    phase: str
    trading_date: str
    started_at: str

    @classmethod
    def create(cls, phase: str, trading_date: str) -> "RunContext":
        day = pd.Timestamp(trading_date).strftime("%Y-%m-%d")
        return cls(f"{day}-{phase}-{uuid.uuid4().hex[:12]}", phase, day, datetime.now().isoformat(timespec="seconds"))

    def as_dict(self) -> dict[str, str]:
        return {"run_id": self.run_id, "phase": self.phase, "date": self.trading_date, "started_at": self.started_at}


def validate_ops_config(ops: dict) -> None:
    if not isinstance(ops, dict):
        raise RunSafetyError("ops 配置必须是映射")
    required = {"paper_state", "nav_history", "last_run", "daily_reports", "trading_logs"}
    paths = ops.get("paths")
    if not isinstance(paths, dict):
        raise RunSafetyError("ops.paths 缺失或类型错误")
    missing = sorted(k for k in required if not str(paths.get(k, "")).strip())
    if missing:
        raise RunSafetyError(f"ops.paths 缺少必填项: {', '.join(missing)}")
    schedule = ops.get("schedule")
    if not isinstance(schedule, dict) or not isinstance(schedule.get("skip_non_trading_days"), bool):
        raise RunSafetyError("ops.schedule.skip_non_trading_days 必须为布尔值")
    try:
        initial_nav = float(ops["paper"]["initial_nav"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RunSafetyError("ops.paper.initial_nav 必须为正数") from exc
    if initial_nav <= 0:
        raise RunSafetyError("ops.paper.initial_nav 必须为正数")


def validate_experiment_config(exp: dict) -> None:
    if not isinstance(exp, dict) or not isinstance(exp.get("strategy"), dict):
        raise RunSafetyError("experiment.strategy 缺失或类型错误")
    strategy = exp["strategy"]
    portfolio = exp.get("portfolio")
    if not isinstance(portfolio, dict):
        raise RunSafetyError("experiment.portfolio 缺失或类型错误")
    try:
        n_holdings = int(strategy["n_holdings"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RunSafetyError("strategy.n_holdings 必须为正整数") from exc
    if n_holdings <= 0:
        raise RunSafetyError("strategy.n_holdings 必须为正整数")
    if str(portfolio.get("rebalance_mode", "")).lower() not in {"full", "hold_review"}:
        raise RunSafetyError("portfolio.rebalance_mode 仅支持 full 或 hold_review")


def atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_write_csv(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    tmp = Path(raw)
    try:
        frame.to_csv(tmp, index=False)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def exclusive_run(lock_path: Path, context: RunContext) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise RunSafetyError(f"已有运行实例占用锁: {lock_path}") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(context.as_dict(), stream, ensure_ascii=False)
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def validate_target_weights(path: Path, target_weights: pd.DataFrame, expected_date: str) -> str:
    expected = pd.Timestamp(expected_date).strftime("%Y-%m-%d")
    if path.parent.name != expected:
        raise RunSafetyError(f"目标权重目录日期 {path.parent.name} 与成交日 {expected} 不匹配")
    missing = sorted({"date", "code", "weight"} - set(target_weights.columns))
    if missing:
        raise RunSafetyError(f"目标权重缺少列: {', '.join(missing)}")
    dates = {pd.Timestamp(v).strftime("%Y-%m-%d") for v in target_weights["date"].dropna().unique()}
    if dates != {expected}:
        raise RunSafetyError(f"目标权重日期 {sorted(dates)} 与成交日 {expected} 不匹配")
    return expected


def send_critical_failure(ops: dict, context: RunContext, error: str) -> bool:
    alerts = ops.get("alerts", {})
    url = get_webhook_url(alerts.get("webhook_url_env", "ALERT_WEBHOOK_URL"))
    if not url:
        return False
    body = {**context.as_dict(), "error": error, "text": f"**量化运行失败**\n- run_id: {context.run_id}\n- 阶段: {context.phase}\n- 交易日: {context.trading_date}\n- 错误: {error}"}
    result = send_webhook_detail(url, "量化运行失败", body, fmt=alerts.get("webhook_format", "generic"))
    return bool(result["ok"])
