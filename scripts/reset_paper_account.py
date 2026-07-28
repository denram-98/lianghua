"""安全重置仿真账户，并为指定交易日建立全新资金曲线。

默认仅预览；必须显式传入 --apply 才会修改账户文件。
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from quant.common.config import load_ops_config, resolve_repo_path
from quant.data.calendar import is_trading_day, previous_trading_day_before
from quant.ops.run_safety import atomic_write_csv, atomic_write_json, validate_ops_config
from quant.paper.portfolio import PortfolioState, load_state, save_state


def _sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def reset_paper_account(
    *,
    state_path: Path,
    nav_history_path: Path,
    archive_dir: Path,
    effective_date: str,
    initial_nav: float,
    apply: bool,
) -> dict:
    effective = pd.Timestamp(effective_date).normalize()
    if not is_trading_day(effective.date()):
        raise ValueError(f"重置生效日不是交易日: {effective:%Y-%m-%d}")
    if initial_nav <= 0:
        raise ValueError("initial_nav 必须大于0")

    guard = pd.Timestamp(
        previous_trading_day_before(effective.strftime("%Y-%m-%d"))
    ).normalize()
    old_state = load_state(state_path)
    if old_state.last_execute_date:
        last_execute = pd.Timestamp(old_state.last_execute_date).normalize()
        if last_execute > guard:
            raise ValueError(
                "当前账户已经执行到重置边界之后，拒绝回退: "
                f"{last_execute:%Y-%m-%d} > {guard:%Y-%m-%d}"
            )

    nav_rows = 0
    nav_first = None
    nav_last = None
    if nav_history_path.exists():
        history = pd.read_csv(nav_history_path)
        nav_rows = len(history)
        if nav_rows:
            nav_first = str(history.iloc[0].get("date"))
            nav_last = str(history.iloc[-1].get("date"))

    manifest = {
        "reset_at": datetime.now().isoformat(timespec="seconds"),
        "effective_date": effective.strftime("%Y-%m-%d"),
        "guard_date": guard.strftime("%Y-%m-%d"),
        "initial_nav": float(initial_nav),
        "state_path": str(state_path),
        "nav_history_path": str(nav_history_path),
        "before": {
            "state": old_state.to_dict(),
            "state_sha256": _sha256(state_path),
            "nav_history_sha256": _sha256(nav_history_path),
            "nav_rows": nav_rows,
            "nav_first_date": nav_first,
            "nav_last_date": nav_last,
        },
        "applied": bool(apply),
    }
    if not apply:
        return manifest

    if archive_dir.exists():
        raise FileExistsError(f"归档目录已存在，拒绝覆盖: {archive_dir}")
    archive_dir.mkdir(parents=True)
    if state_path.exists():
        shutil.copy2(state_path, archive_dir / state_path.name)
    if nav_history_path.exists():
        shutil.copy2(nav_history_path, archive_dir / nav_history_path.name)

    new_state = PortfolioState(
        nav=float(initial_nav),
        cash=float(initial_nav),
        holdings={},
        last_signal_date=guard.strftime("%Y-%m-%d"),
        last_execute_date=guard.strftime("%Y-%m-%d"),
        open_nav=float(initial_nav),
        open_nav_date=guard.strftime("%Y-%m-%d"),
        initial_nav=float(initial_nav),
    )
    save_state(state_path, new_state)
    atomic_write_csv(
        nav_history_path,
        pd.DataFrame(
            [{"date": guard.strftime("%Y-%m-%d"), "nav": float(initial_nav)}]
        ),
    )
    manifest["after"] = {
        "state": new_state.to_dict(),
        "nav_history": [
            {"date": guard.strftime("%Y-%m-%d"), "nav": float(initial_nav)}
        ],
    }
    atomic_write_json(archive_dir / "reset_manifest.json", manifest)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="安全重置仿真账户")
    parser.add_argument("--effective-date", required=True, help="新账户首个交易日")
    parser.add_argument(
        "--initial-nav",
        type=float,
        default=None,
        help="新账户初始净值；默认读取 ops.paper.initial_nav",
    )
    parser.add_argument("--apply", action="store_true", help="实际执行；缺省仅预览")
    args = parser.parse_args()

    ops = load_ops_config()
    validate_ops_config(ops)
    paths = ops.get("paths", {})
    state_path = resolve_repo_path(
        paths.get("paper_state", "final work/reports/paper/portfolio_state.json")
    )
    nav_path = resolve_repo_path(
        paths.get("nav_history", "final work/reports/paper/nav_history.csv")
    )
    initial_nav = (
        float(args.initial_nav)
        if args.initial_nav is not None
        else float(ops.get("paper", {}).get("initial_nav", 1.0))
    )
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    archive_dir = (
        state_path.parent
        / "archive"
        / f"reset_{pd.Timestamp(args.effective_date):%Y%m%d}_{stamp}"
    )
    manifest = reset_paper_account(
        state_path=state_path,
        nav_history_path=nav_path,
        archive_dir=archive_dir,
        effective_date=args.effective_date,
        initial_nav=initial_nav,
        apply=args.apply,
    )

    mode = "已执行" if args.apply else "预览"
    print(f"[{mode}] 仿真账户重置")
    print(f"    生效日: {manifest['effective_date']}")
    print(f"    防重复边界: {manifest['guard_date']}")
    print(f"    初始净值: {manifest['initial_nav']}")
    if args.apply:
        print(f"    归档目录: {archive_dir}")
        print(f"    新状态: {state_path}")
        print(f"    新净值历史: {nav_path}")
    else:
        print("    未修改文件；确认后增加 --apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
