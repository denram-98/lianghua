"""回测研究子项目启动器。"""
from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
PIPELINE = ROOT / "pipeline"
SCRIPTS = ROOT / "scripts"


@dataclass(frozen=True)
class Entry:
    key: str
    title: str
    script: Path
    extra_args: tuple[str, ...] = ()


ENTRIES = (
    Entry("fetch", "拉取 BaoStock 5 分钟历史", SCRIPTS / "fetch_historical.py"),
    Entry("research", "因子研究 (IC/分组)", PIPELINE / "run_research.py"),
    Entry("backtest", "历史回测（日线）", PIPELINE / "run_backtest.py"),
    Entry("intraday", "日内回测（5 分钟）", PIPELINE / "run_intraday_backtest.py"),
    Entry("paper", "仿真审计 (周频)", PIPELINE / "run_paper.py"),
)
KEY_TO_ENTRY = {e.key: e for e in ENTRIES}
PIPELINE_KEYS = ("fetch", "research", "backtest", "paper")


def _run(entry: Entry, extra: list[str] | None = None) -> int:
    cmd = [sys.executable, str(entry.script), *entry.extra_args]
    if extra:
        cmd.extend(extra)
    print(f"\n>>> {' '.join(cmd)}\n")
    return int(subprocess.call(cmd, cwd=str(REPO)) or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回测研究子项目")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--run", metavar="KEY")
    parser.add_argument("--pipeline", action="store_true", help="fetch → research → backtest → paper")
    parser.add_argument("extra", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    if args.list:
        for e in ENTRIES:
            print(f"  {e.key:10s}  {e.title}")
        return 0

    if args.pipeline:
        for key in PIPELINE_KEYS:
            rc = _run(KEY_TO_ENTRY[key])
            if rc != 0:
                return rc
        return 0

    if args.run:
        entry = KEY_TO_ENTRY.get(args.run.strip().lower())
        if entry is None:
            print(f"未知入口: {args.run}，使用 --list")
            return 1
        extra = [a for a in args.extra if a != "--"]
        return _run(entry, extra or None)

    print("回测研究子项目 — 使用 --list / --run fetch / --pipeline")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
