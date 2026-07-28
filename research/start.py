"""研究子项目启动器：历史数据、因子研究、日线/日内回测与仿真审计。"""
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
    hint: str = ""


ENTRIES = (
    Entry(
        "fetch",
        "拉取 BaoStock 5 分钟历史",
        SCRIPTS / "fetch_historical.py",
        hint="产出 data/prices_baostock/prices.parquet",
    ),
    Entry("research", "因子研究 (IC/分组)", PIPELINE / "run_research.py", hint="读取共享日线策略"),
    Entry("backtest", "日线历史回测", PIPELINE / "run_backtest.py", hint="5 分钟缓存聚合为日线"),
    Entry(
        "intraday",
        "5 分钟日内回测（独立分支）",
        PIPELINE / "run_intraday_backtest.py",
        hint="读取 experiment_intraday.yaml；不包含在 pipeline 中",
    ),
    Entry("paper", "全历史仿真审计", PIPELINE / "run_paper.py", hint="写入 research/reports/paper"),
)
KEY_TO_ENTRY = {e.key: e for e in ENTRIES}
PIPELINE_KEYS = ("fetch", "research", "backtest", "paper")


def _run(entry: Entry, extra: list[str] | None = None) -> int:
    if not entry.script.exists():
        print(f"找不到脚本: {entry.script}")
        return 1
    cmd = [sys.executable, str(entry.script), *entry.extra_args]
    if extra:
        cmd.extend(extra)
    print(f"\n>>> {' '.join(cmd)}\n")
    return int(subprocess.call(cmd, cwd=str(REPO)) or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="回测研究子项目",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例: python research/start.py --pipeline\n"
            "      python research/start.py --run intraday\n"
            "      python research/start.py --run fetch -- --max-stocks 5"
        ),
    )
    parser.add_argument("--list", action="store_true", help="列出研究入口")
    parser.add_argument("--run", metavar="KEY", help="运行指定 key")
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="BaoStock 历史 → 因子研究 → 日线回测 → 全历史仿真审计",
    )
    parser.add_argument("extra", nargs=argparse.REMAINDER, help="传给子脚本的参数，前加 --")
    args = parser.parse_args(argv)

    if args.list:
        for e in ENTRIES:
            print(f"  {e.key:10s}  {e.title}")
            print(f"              {e.script.relative_to(REPO)}")
            if e.hint:
                print(f"              {e.hint}")
        return 0

    if args.pipeline:
        print("研究流水线: fetch → research → backtest → paper（intraday 为独立分支）")
        for key in PIPELINE_KEYS:
            print(f"\n--- {key}: {KEY_TO_ENTRY[key].title} ---")
            rc = _run(KEY_TO_ENTRY[key])
            if rc != 0:
                print(f"步骤 {key} 失败 (exit={rc})，流水线停止")
                return rc
        print("\n研究流水线完成，产出位于 research/reports/")
        return 0

    if args.run:
        entry = KEY_TO_ENTRY.get(args.run.strip().lower())
        if entry is None:
            print(f"未知入口: {args.run}，使用 --list")
            return 1
        extra = [a for a in args.extra if a != "--"]
        return _run(entry, extra or None)

    print("回测研究子项目（与日常运维数据隔离）\n")
    for e in ENTRIES:
        print(f"  {e.key:10s}  {e.title}")
    print("\n使用 --run KEY 执行单步，或使用 --pipeline 执行日线研究流水线。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
