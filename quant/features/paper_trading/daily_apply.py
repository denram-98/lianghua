"""仿真盘日更编排（单一实现）。"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import pandas as pd

from quant.common.config import load_data_config, load_ops_config, resolve_repo_path
from quant.data.codes import normalize_stock_code
from quant.features.data_ingestion import (
    build_tradable_universe,
    build_realtime_for_open,
    load_prices_from_experiment,
)
from quant.features.portfolio_construction import make_cost_model
from quant.paper.portfolio import ensure_today_open_nav
from quant.ops.run_safety import atomic_write_csv, validate_ops_config, validate_target_weights

from .state import (
    PortfolioState,
    append_nav_history,
    apply_daily_rebalance,
    load_state,
    mark_to_market,
    save_state,
)


def _collect_target_weight_files(daily_root: Path) -> list[Path]:
    files = list(daily_root.glob("*/target_weights.csv"))
    return sorted(files, key=lambda p: p.parent.name)


def _read_target_weights(path: Path) -> pd.DataFrame:
    tw = pd.read_csv(path, parse_dates=["date"])
    tw["code"] = tw["code"].astype(str).str.zfill(6)
    return tw


def resolve_trades_archive_path(daily_root: Path, trades: pd.DataFrame) -> Path:
    """按成交日（execute_date）确定 actual_trades.csv 路径。"""
    if trades.empty:
        raise ValueError("trades 为空，无法确定成交日目录")
    if "execute_date" not in trades.columns:
        raise ValueError("trades 缺少 execute_date 列")
    execute_key = pd.Timestamp(trades["execute_date"].iloc[0]).strftime("%Y-%m-%d")
    out_dir = daily_root / execute_key
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / "actual_trades.csv"


def _execution_quote_codes(
    state: PortfolioState,
    target_weights: pd.DataFrame,
) -> list[str]:
    """开盘成交需补价的代码：目标持仓 ∪ 实际持仓（旧仓卖出也需要开盘价）。"""
    target_codes = target_weights["code"].astype(str).map(normalize_stock_code)
    holding_codes = [normalize_stock_code(c) for c in state.holdings]
    return sorted(set(target_codes) | set(holding_codes))


def _codes_needing_open_supplement(
    prices: pd.DataFrame,
    execute_date: pd.Timestamp,
    codes: list[str],
) -> list[str]:
    """返回执行日仍缺有效开盘价的代码。"""
    wanted = sorted({normalize_stock_code(c) for c in codes})
    if not wanted:
        return []
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    frame["code"] = frame["code"].astype(str).map(normalize_stock_code)
    exec_day = frame[frame["date"] == pd.Timestamp(execute_date)]
    if exec_day.empty:
        return wanted
    have_open = set(
        exec_day.loc[exec_day["open"].notna() & (exec_day["open"] > 0), "code"].astype(str)
    )
    return [c for c in wanted if c not in have_open]


def _supplement_open_prices(
    prices: pd.DataFrame,
    execute_date: pd.Timestamp,
    codes: list[str],
    *,
    data_cfg: dict | None = None,
    sleep_fn=time.sleep,
) -> pd.DataFrame:
    """用开盘专用接口补价；现价、旧缓存和未验证报价都不可成交。"""
    frame = prices.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    frame["code"] = frame["code"].astype(str).map(normalize_stock_code)
    execute_date = pd.Timestamp(execute_date).normalize()
    audit_defaults = {
        "price_source": None,
        "price_asof": None,
        "open_verified": False,
        "fallback_sources": "",
        "open_status": "data_error",
        "open_message": "",
    }
    for col, default in audit_defaults.items():
        if col not in frame.columns:
            frame[col] = default

    day_mask = frame["date"] == execute_date
    valid_local = day_mask & frame["open"].notna() & (frame["open"] > 0)
    frame.loc[valid_local, "price_source"] = frame.loc[
        valid_local, "price_source"
    ].fillna("local_daily")
    frame.loc[valid_local, "price_asof"] = frame.loc[
        valid_local, "price_asof"
    ].fillna(execute_date + pd.Timedelta(hours=9, minutes=30))
    frame.loc[valid_local, "open_verified"] = True
    frame.loc[valid_local, "open_status"] = "verified"

    local_suspended: set[str] = set()
    if "is_suspended" in frame.columns:
        suspended_mask = day_mask & frame["is_suspended"].fillna(False).astype(bool)
        local_suspended = set(frame.loc[suspended_mask, "code"])
        frame.loc[suspended_mask, "open_status"] = "suspended"

    missing = _codes_needing_open_supplement(frame, execute_date, codes)
    pending = [code for code in missing if code not in local_suspended]
    if not missing:
        return frame

    cfg = data_cfg if data_cfg is not None else load_data_config()
    open_cfg = cfg.get("realtime", {}).get("open_execution", {})
    retry_seconds = [int(v) for v in open_cfg.get("retry_seconds", [0, 10, 30, 60])]
    retry_seconds = sorted({max(0, value) for value in retry_seconds}) or [0]
    if execute_date != pd.Timestamp.now().normalize():
        retry_seconds = [0]
    manager = build_realtime_for_open(cfg)
    results_by_code: dict[str, object] = {}
    started = time.monotonic()

    for retry_at in retry_seconds:
        if not pending:
            break
        wait_for = retry_at - (time.monotonic() - started)
        if wait_for > 0:
            sleep_fn(wait_for)
        results = manager.get_open_quotes(
            pending,
            execute_date,
            earliest_time=str(open_cfg.get("earliest_quote_time", "09:30:00")),
            min_confirmations=int(open_cfg.get("min_confirmations", 1)),
            absolute_tolerance=float(open_cfg.get("absolute_tolerance", 0.01)),
            relative_tolerance=float(open_cfg.get("relative_tolerance", 0.001)),
        )
        for result in results:
            results_by_code[result.code] = result
        pending = [
            code
            for code in pending
            if getattr(results_by_code.get(code), "status", "data_error")
            not in {"verified", "suspended"}
        ]

    replacement_codes = set(results_by_code)
    if replacement_codes:
        frame = frame[
            ~(
                (frame["date"] == execute_date)
                & frame["code"].isin(replacement_codes)
            )
        ]

    rows: list[dict] = []
    for code in missing:
        if code in local_suspended:
            continue
        result = results_by_code.get(code)
        status = getattr(result, "status", "data_error")
        verified = bool(getattr(result, "open_verified", False))
        open_price = getattr(result, "open_price", None) if verified else None
        rows.append(
            {
                "date": execute_date,
                "code": code,
                "open": open_price,
                "close": open_price,
                "is_suspended": status == "suspended",
                "is_st": False,
                "price_source": getattr(result, "price_source", None),
                "price_asof": getattr(result, "price_asof", None),
                "open_verified": verified,
                "fallback_sources": "|".join(
                    getattr(result, "fallback_sources", []) or []
                ),
                "open_status": status,
                "open_message": getattr(result, "message", "no_result"),
            }
        )
    if rows:
        frame = pd.concat([frame, pd.DataFrame(rows)], ignore_index=True)

    verified_count = sum(row["open_verified"] for row in rows)
    status_counts = pd.Series(
        [row["open_status"] for row in rows]
        + ["suspended"] * len(local_suspended),
        dtype="object",
    ).value_counts()
    print(
        f"    开盘报价补齐 {verified_count}/{len(missing)}；"
        f"状态={status_counts.to_dict()}"
    )
    unresolved = sum(
        row["open_status"] not in {"verified", "suspended"} for row in rows
    )
    unresolved_ratio = unresolved / max(1, len(codes))
    max_ratio = float(open_cfg.get("max_unresolved_ratio", 0.20))
    if unresolved_ratio > max_ratio:
        raise RuntimeError(
            "开盘行情未验证比例超限，终止整个调仓："
            f"{unresolved}/{len(codes)}={unresolved_ratio:.1%} > {max_ratio:.1%}"
        )
    return frame


def run_paper_daily_update(
    *,
    day: str | None = None,
    ops: dict | None = None,
) -> int:
    ops = ops if ops is not None else load_ops_config()
    validate_ops_config(ops)
    paths = ops.get("paths", {})
    day = day or datetime.now().strftime("%Y-%m-%d")
    daily_root = resolve_repo_path(paths.get("daily_reports", "final work/reports/daily"))
    state_path = resolve_repo_path(
        paths.get("paper_state", "final work/reports/paper/portfolio_state.json")
    )
    nav_hist_path = resolve_repo_path(
        paths.get("nav_history", "final work/reports/paper/nav_history.csv")
    )

    print(f"[仿真日更] {datetime.now()}")

    candidates = [daily_root / day / "target_weights.csv"]
    candidates = [path for path in candidates if path.exists()]
    if not candidates:
        print(f"    无目标权重文件（{daily_root}），跳过调仓")
        state = load_state(state_path)
        if state.holdings:
            prices = build_tradable_universe(load_prices_from_experiment())
            latest = prices["date"].max()
            state = mark_to_market(state, prices, latest)
            state, open_locked = ensure_today_open_nav(state, day, prices=prices)
            if open_locked:
                print(f"    开盘基准 NAV={state.open_nav:.6f}（{day}）")
            save_state(state_path, state)
            append_nav_history(nav_hist_path, day, state.nav)
        return 0

    prices = build_tradable_universe(load_prices_from_experiment())
    state = load_state(state_path)
    if state.nav == 1.0 and not state.holdings:
        state.initial_nav = float(ops.get("paper", {}).get("initial_nav", 1.0))
        state.cash = state.initial_nav

    cost_model = make_cost_model()
    any_trades = False
    for tgt_path in candidates:
        target_weights = _read_target_weights(tgt_path)
        validate_target_weights(tgt_path, target_weights, day)
        decision_date = target_weights["date"].max()
        decision_key = decision_date.strftime("%Y-%m-%d")
        if state.last_signal_date and decision_key <= state.last_signal_date:
            continue

        prev_signal = state.last_signal_date
        execute_date = pd.Timestamp(decision_date)
        codes = _execution_quote_codes(state, target_weights)
        prices = _supplement_open_prices(prices, execute_date, codes)

        state, trades = apply_daily_rebalance(state, prices, target_weights, cost_model)
        if not trades.empty:
            any_trades = True
            trades_path = resolve_trades_archive_path(daily_root, trades)
            if trades_path.exists():
                raise RuntimeError(f"成交归档已存在，拒绝重复成交: {trades_path}")
            atomic_write_csv(trades_path, trades)
            execute_key = pd.Timestamp(trades["execute_date"].iloc[0]).strftime("%Y-%m-%d")
            print(
                f"    成交 {len(trades)} 笔（决策日 {decision_key}，"
                f"当日开盘成交 {execute_key}）"
                f" → {trades_path}"
            )
        elif state.last_signal_date != prev_signal:
            pass
        else:
            exe_str = execute_date.strftime("%Y-%m-%d")
            print(
                f"    决策 {decision_key} 暂未成交：需 {exe_str} 开盘价"
                f"（当前行情至 {prices['date'].max().date()}）"
            )

    state, open_locked = ensure_today_open_nav(state, day, prices=prices)
    if open_locked:
        print(f"    开盘基准 NAV={state.open_nav:.6f}（{day}）")

    save_state(state_path, state)
    append_nav_history(nav_hist_path, day, state.nav)

    if not any_trades and not state.holdings:
        print("    无新调仓（当日开盘价未到，或决策已处理）")

    print(f"    NAV={state.nav:.6f} 持仓={len(state.holdings)} → {state_path}")
    return 0
