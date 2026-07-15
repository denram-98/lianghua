"""临时：重置 2026-06-26 开盘执行状态，便于复测 open_execute 旧仓补价修复。

用法:
    python scripts/_reset_open_execute_retest.py          # 仅重置状态
    python scripts/_reset_open_execute_retest.py --run    # 重置后立即跑 open_execute

确认修复后请删除本脚本。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DAY = "2026-06-26"
OLD_HOLDINGS = {
    "301536": 5.360912702416942e-05,
    "600295": 0.00036105707805443533,
    "600498": 7.660825856203148e-05,
    "600901": 0.0007506909720279431,
    "601928": 0.0005349283824537512,
    "603345": 5.487360576572749e-05,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="重置 2026-06-26 open_execute 复测环境")
    parser.add_argument(
        "--run",
        action="store_true",
        help="重置后立刻执行 scripts/run_open_execute.py",
    )
    args = parser.parse_args()

    state_path = ROOT / "final work" / "reports" / "paper" / "portfolio_state.json"
    trades_path = ROOT / "final work" / "reports" / "daily" / DAY / "actual_trades.csv"
    backup_dir = ROOT / "final work" / "reports" / "daily" / DAY / "_retest_backup"
    backup_dir.mkdir(parents=True, exist_ok=True)

    if not state_path.exists():
        print(f"!! 找不到 {state_path}")
        return 1

    with state_path.open(encoding="utf-8") as f:
        state = json.load(f)

  # 备份
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(state_path, backup_dir / f"portfolio_state_{ts}.json")
    if trades_path.exists():
        shutil.copy2(trades_path, backup_dir / f"actual_trades_{ts}.csv")

    holdings = {str(k).zfill(6): float(v) for k, v in state.get("holdings", {}).items()}
    holdings.update(OLD_HOLDINGS)

    state["holdings"] = holdings
    state["last_signal_date"] = "2026-06-25"
    state["last_execute_date"] = "2026-06-25"
    state["open_nav_date"] = None
    state["open_nav"] = None

    with state_path.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    if trades_path.exists():
        trades_path.unlink()

    print("=== 已重置 open_execute 复测环境 ===")
    print(f"state:  {state_path}")
    print(f"trades: 已删除 {trades_path.name}（备份在 {backup_dir}）")
    print(f"last_signal_date -> 2026-06-25")
    print(f"已加回旧仓 6 只: {sorted(OLD_HOLDINGS)}")
    print(f"当前持仓数: {len(holdings)}")
    print()
    print("下一步:")
    print("  python scripts/run_open_execute.py")
    print("然后检查:")
    print(f"  {trades_path}")
    print("  旧仓 6 只应为 filled 且 price > 0")

    if args.run:
        import subprocess

        print("\n>>> 正在运行 open_execute ...")
        rc = subprocess.call([sys.executable, str(ROOT / "scripts" / "run_open_execute.py")])
        return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
