"""开盘调仓执行：09:30 前后按当日开盘价完成仿真调仓。"""
from __future__ import annotations

import json
from datetime import datetime

from quant.common.config import load_ops_config, resolve_repo_path
from quant.data import is_trading_day
from quant.ops.run_safety import (
    RunContext,
    atomic_write_json,
    exclusive_run,
    send_critical_failure,
    validate_ops_config,
)

from .daily_apply import run_paper_daily_update


def _write_last_run(path, payload: dict) -> None:
    atomic_write_json(path, payload)


def run_open_execute(*, ops: dict | None = None) -> int:
    """在决策已生成后，用当日开盘价执行仿真调仓。"""
    ops = ops if ops is not None else load_ops_config()
    validate_ops_config(ops)
    paths = ops.get("paths", {})
    day = datetime.now().strftime("%Y-%m-%d")
    log_path = resolve_repo_path(paths.get("trading_logs", "logs/trading")) / f"{day}.log"
    last_run_path = resolve_repo_path(
        paths.get("last_run", "final work/reports/ops/last_run.json")
    )
    context = RunContext.create("open_execute", day)
    lock_path = last_run_path.with_name("open_execute.lock")

    def _log(msg: str) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}\n"
        with log_path.open("a", encoding="utf-8") as f:
            f.write(line)
        print(msg)

    if ops.get("schedule", {}).get("skip_non_trading_days", True):
        if not is_trading_day(datetime.now().date()):
            _log("SKIP open_execute 非交易日")
            return 0

    _log(f"=== 开盘调仓开始 run_id={context.run_id}（当日开盘价） ===")
    try:
        with exclusive_run(lock_path, context):
            rc = run_paper_daily_update(ops=ops, day=day)
            ok = rc == 0
            err = "" if ok else f"exit={rc}"
    except Exception as e:
        ok = False
        err = str(e)
        rc = 1
        _log(f"FAIL open_execute: {e}")
        send_critical_failure(ops, context, err)

    existing: dict = {}
    if last_run_path.exists():
        try:
            with last_run_path.open(encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            existing = {}

    steps = list(existing.get("steps", []))
    steps.append({"name": "open_execute", "ok": ok, "error": err})

    _write_last_run(
        last_run_path,
        {
            **existing,
            **context.as_dict(),
            "date": day,
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "phase": "open_execute",
            "skipped": False,
            "ok": all(step.get("ok", False) for step in steps),
            "steps": steps,
            "paper_state": str(
                resolve_repo_path(
                    paths.get("paper_state", "final work/reports/paper/portfolio_state.json")
                )
            ),
        },
    )
    _log(f"=== 开盘调仓结束 ok={ok} ===")
    return rc
