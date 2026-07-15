"""日常盘中分钟级调整（ops 专用）。"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, time as dtime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.common.config import load_ops_config
from quant.data import is_trading_day
from quant.features.ops_intraday import run_intraday_adjustment


def _is_trading_hour(now: datetime) -> bool:
    t = now.time()
    return dtime(9, 30) <= t <= dtime(11, 30) or dtime(13, 0) <= t <= dtime(15, 0)


def _session_done(now: datetime, session_end: str) -> bool:
    try:
        h, m = map(int, session_end.split(":"))
    except ValueError:
        h, m = 15, 5
    return now.time() >= dtime(h, m)


def main() -> int:
    parser = argparse.ArgumentParser(description="日常盘中分钟级调整")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="将日内目标权重应用到仿真持仓；默认只生成建议文件",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略 enabled/cooldown 限制，强制运行一轮",
    )
    parser.add_argument("--loop", action="store_true", help="按配置间隔持续运行至收盘")
    parser.add_argument("--interval-sec", type=int, default=None, help="覆盖循环间隔秒数")
    args = parser.parse_args()

    if not args.loop:
        return run_intraday_adjustment(apply=args.apply, force=args.force)

    ops = load_ops_config()
    if ops.get("schedule", {}).get("skip_non_trading_days", True):
        if not is_trading_day(datetime.now().date()):
            print("[日内调整] 非交易日，退出")
            return 0
    intraday = ops.get("intraday_adjust", {})
    monitor = ops.get("monitor", {})
    interval = int(args.interval_sec or intraday.get("interval_sec") or monitor.get("interval_sec", 60))
    session_end = str(monitor.get("session_end", "15:05"))
    print(f"[日内调整] loop 启动 interval={interval}s apply={args.apply}")
    while True:
        now = datetime.now()
        if _session_done(now, session_end):
            print(f"[{now}] 已过收盘监控时段，退出")
            return 0
        if args.force or _is_trading_hour(now):
            rc = run_intraday_adjustment(apply=args.apply, force=args.force, now=now, ops=ops)
            if rc != 0:
                return rc
        else:
            print(f"[{now}] 非连续竞价时段（等待中）")
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
