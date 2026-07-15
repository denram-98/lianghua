"""仿真盘日更编排（单一实现）。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from quant.common.config import load_ops_config, resolve_repo_path
from quant.data.codes import normalize_stock_code
from quant.features.data_ingestion import (
    build_tradable_universe,
    load_prices_from_experiment,
    build_realtime_from_data_config,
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
) -> pd.DataFrame:
    """执行日开盘价缺失时，用实时行情补齐（仅补仍缺失的代码）。"""
    missing = _codes_needing_open_supplement(prices, execute_date, codes)
    if not missing:
        return prices
    try:
        rt_mgr = build_realtime_from_data_config()
        quotes = rt_mgr.get_quotes(missing)
        rows: list[dict] = []
        for q in quotes:
            open_p = q.open_price or q.price
            close_p = q.price or q.open_price
            if open_p is None and close_p is None:
                continue
            rows.append(
                {
                    "date": pd.Timestamp(execute_date).strftime("%Y-%m-%d"),
                    "code": normalize_stock_code(q.code),
                    "open": open_p,
                    "close": close_p,
                    "is_suspended": False,
                    "is_st": False,
                }
            )
        if rows:
            prices = pd.concat([prices, pd.DataFrame(rows)], ignore_index=True)
            print(
                f"    用实时行情补齐 {len(rows)}/{len(missing)} 只股票的 "
                f"{pd.Timestamp(execute_date).strftime('%Y-%m-%d')} 开盘价"
            )
    except Exception as e:
        print(f"    实时补价失败: {e}")
    return prices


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
