from pathlib import Path

import pandas as pd
import pytest

from quant.ops.run_safety import (
    RunContext,
    RunSafetyError,
    atomic_write_json,
    exclusive_run,
    validate_ops_config,
    validate_target_weights,
)


def valid_ops() -> dict:
    return {
        "schedule": {"skip_non_trading_days": True},
        "paths": {
            "paper_state": "state.json",
            "nav_history": "nav.csv",
            "last_run": "run.json",
            "daily_reports": "daily",
            "trading_logs": "logs",
        },
        "paper": {"initial_nav": 1.0},
    }


def test_ops_config_fails_fast_on_missing_path():
    ops = valid_ops()
    del ops["paths"]["paper_state"]
    with pytest.raises(RunSafetyError, match="paper_state"):
        validate_ops_config(ops)


def test_target_weights_must_match_execution_date(tmp_path: Path):
    path = tmp_path / "2026-06-09" / "target_weights.csv"
    frame = pd.DataFrame(
        {"date": ["2026-06-08"], "code": ["600519"], "weight": [1.0]}
    )
    with pytest.raises(RunSafetyError, match="不匹配"):
        validate_target_weights(path, frame, "2026-06-09")


def test_exclusive_run_rejects_duplicate(tmp_path: Path):
    lock = tmp_path / "open.lock"
    context = RunContext.create("open_execute", "2026-06-09")
    with exclusive_run(lock, context):
        with pytest.raises(RunSafetyError, match="占用锁"):
            with exclusive_run(lock, context):
                pass
    assert not lock.exists()


def test_atomic_json_replaces_existing_file(tmp_path: Path):
    path = tmp_path / "state.json"
    path.write_text('{"old": true}', encoding="utf-8")
    atomic_write_json(path, {"new": True})
    assert '"new": true' in path.read_text(encoding="utf-8")
