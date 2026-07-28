"""量化系统统一启动器 — 研究、回测与日常仿真运维入口。

用法:
    python start.py              # 交互菜单
    python start.py --list       # 列出所有入口
    python start.py --run KEY    # 按 key 运行（推荐，编号可能随菜单更新）
    python start.py --run morning
    python start.py --pipeline   # 研究流水线：BaoStock 历史→研究→回测→仿真审计
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FW_PIPELINE = ROOT / "final work" / "pipeline"
RESEARCH_PIPELINE = ROOT / "research" / "pipeline"
RESEARCH_SCRIPTS = ROOT / "research" / "scripts"
SCRIPTS = ROOT / "scripts"


@dataclass(frozen=True)
class Entry:
    key: str
    title: str
    script: Path
    extra_args: tuple[str, ...] = ()
    hint: str = ""
    deprecated: bool = False
    replacement: str = ""
    shell: bool = False  # True = PowerShell 脚本


ENTRIES: tuple[Entry, ...] = (
    # --- 数据 ---
    Entry("fetch", "拉取日线并缓存（日常）", SCRIPTS / "fetch_market_data.py", hint="产出 data/prices/prices.parquet"),
    Entry(
        "fetch_research",
        "拉取 BaoStock 5 分钟历史（回测）",
        RESEARCH_SCRIPTS / "fetch_historical.py",
        hint="产出 data/prices_baostock/prices.parquet",
    ),
    Entry(
        "realtime",
        "拉取实时行情快照",
        SCRIPTS / "fetch_realtime_quotes.py",
        hint="可加 --codes 600519,000001",
    ),
    Entry("token", "检查 Tushare Token", SCRIPTS / "_check_tushare_token.py"),
    # --- 研究 / 回测（research 子项目）---
    Entry("research", "因子研究 (IC/分组)", RESEARCH_PIPELINE / "run_research.py"),
    Entry("backtest", "历史回测", RESEARCH_PIPELINE / "run_backtest.py"),
    Entry("intraday", "日内回测（5 分钟）", RESEARCH_PIPELINE / "run_intraday_backtest.py"),
    Entry(
        "check_health",
        "检查元数据与财务",
        SCRIPTS / "check_cache_health.py",
        hint="判断是否需要 fetch / enrich_financials",
    ),
    Entry(
        "enrich_financials",
        "补全财务指标",
        SCRIPTS / "enrich_financials.py",
        hint="fina_indicator → roe/净利率等写入 parquet",
    ),
    Entry("paper_full", "全历史仿真审计 (建议周频)", RESEARCH_PIPELINE / "run_paper.py"),
    # --- 日常运维 ---
    Entry(
        "morning",
        "盘前决策 (推荐)",
        SCRIPTS / "run_morning.py",
        hint="08:30：拉数+目标权重；不执行仿真成交",
    ),
    Entry(
        "open_execute",
        "开盘调仓 (仿真)",
        SCRIPTS / "run_open_execute.py",
        hint="09:31：校验当日目标权重并按开盘行情更新仿真账户",
    ),
    Entry("daily", "仅生成盘前目标权重", FW_PIPELINE / "run_daily.py", hint="不拉数、不成交"),
    Entry(
        "paper_daily",
        "仿真日更底层入口",
        SCRIPTS / "paper_apply_daily.py",
        hint="通常由 open_execute 调用；手工运行前须确认日期和目标权重",
    ),
    Entry(
        "intraday_adjust",
        "盘中分钟级调整建议",
        SCRIPTS / "run_intraday_adjust.py",
        hint="默认只生成 intraday_target_weights；加 --apply 改仿真持仓",
    ),
    Entry("monitor", "盘中监控 (单次)", SCRIPTS / "monitor.py"),
    Entry(
        "monitor_loop",
        "盘中监控 (循环至收盘)",
        SCRIPTS / "monitor.py",
        extra_args=("--loop",),
        hint="Ctrl+C 或 monitor_stop 退出",
    ),
    Entry(
        "monitor_stop",
        "停止盘中持续监控",
        SCRIPTS / "monitor.py",
        extra_args=("--stop",),
    ),
    Entry("eod", "盘后复盘", SCRIPTS / "eod_review.py"),
    Entry(
        "emergency",
        "紧急停盘 (模板)",
        SCRIPTS / "emergency_stop.py",
        extra_args=("manual",),
        hint="需自行接入券商卖单",
    ),
    # --- 运维 / 已弃用 ---
    Entry(
        "win_tasks",
        "注册 Windows 任务计划",
        SCRIPTS / "ops" / "register_windows_tasks.ps1",
        hint="创建 Fetch/Morning/Monitor/OpenExecute/Eod 五个工作日任务",
        shell=True,
    ),
    Entry(
        "daily_prep",
        "盘前 (旧 daily_prep，已弃用)",
        SCRIPTS / "daily_prep.py",
        deprecated=True,
        replacement="morning（生产）或 daily（单步）",
    ),
    Entry(
        "checklist",
        "质量与成本压测 (旧)",
        FW_PIPELINE / "checklist.py",
        deprecated=True,
        replacement="check_health（日常数据）或 research/backtest（研究验证）",
        hint="保留旧成本压测兼容入口",
    ),
)

KEY_TO_ENTRY = {e.key: e for e in ENTRIES}
MENU_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "日常运维（按交易日流程）",
        (
            "fetch",
            "morning",
            "open_execute",
            "monitor",
            "monitor_loop",
            "monitor_stop",
            "intraday_adjust",
            "eod",
            "daily",
            "paper_daily",
        ),
    ),
    (
        "研究与回测",
        ("fetch_research", "research", "backtest", "intraday", "paper_full"),
    ),
    (
        "数据检查与运维工具",
        ("realtime", "token", "check_health", "enrich_financials", "win_tasks", "emergency"),
    ),
    ("兼容入口（不建议新流程使用）", ("daily_prep", "checklist")),
)
MENU_ORDER = [key for _, keys in MENU_SECTIONS for key in keys]

# 回测研究一条龙（research 子项目）
PIPELINE_KEYS = ("fetch_research", "research", "backtest", "paper_full")


def _python() -> str:
    return sys.executable


def _run_entry(entry: Entry, *, extra: list[str] | None = None) -> int:
    if not entry.script.exists():
        print(f"!! 找不到脚本: {entry.script}")
        return 1
    if entry.deprecated:
        replacement = f"，请改用 {entry.replacement}" if entry.replacement else ""
        print(f"!! 注意: 该入口已弃用{replacement}")

    args: list[str] = []
    if entry.shell:
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(entry.script),
        ]
    else:
        cmd = [_python(), str(entry.script), *entry.extra_args]
        if extra:
            cmd.extend(extra)

    print(f"\n>>> {' '.join(cmd)}")
    print(f"    cwd: {ROOT}\n")
    proc = subprocess.run(cmd, cwd=str(ROOT))
    return int(proc.returncode or 0)


def _print_menu() -> None:
    print("\n" + "=" * 60)
    print("  A股量化实战系统 — 统一启动器 (start.py)")
    print("=" * 60)
    number_by_key = {key: i for i, key in enumerate(MENU_ORDER, start=1)}
    for section, keys in MENU_SECTIONS:
        print(f"\n  {section}")
        for key in keys:
            e = KEY_TO_ENTRY[key]
            tag = " [弃用]" if e.deprecated else ""
            print(f"  {number_by_key[key]:2d}. [{e.key}]{tag} {e.title}")
            if e.hint:
                print(f"      {e.hint}")
    print("-" * 60)
    print("  p. 研究流水线: BaoStock 历史 → 因子研究 → 日线回测 → 仿真审计")
    print("  r. 实时行情 (输入股票代码，回车跳过=走配置股票池)")
    print("  q. 退出（也可直接输入 key，例如 morning / open_execute）")
    print("=" * 60)


def _resolve_choice(raw: str) -> Entry | str | None:
    raw = raw.strip().lower()
    if raw in ("q", "quit", "exit", "0"):
        return None
    if raw in ("p", "pipeline"):
        return "pipeline"
    if raw in ("r", "realtime"):
        return "realtime_interactive"
    if raw.isdigit():
        idx = int(raw)
        if 1 <= idx <= len(MENU_ORDER):
            return KEY_TO_ENTRY[MENU_ORDER[idx - 1]]
        print(f"!! 编号请在 1–{len(MENU_ORDER)} 之间")
        return "invalid"
    if raw in KEY_TO_ENTRY:
        return KEY_TO_ENTRY[raw]
    print("!! 无效输入，请输入编号、命令 key（如 morning）或 q 退出")
    return "invalid"


def _run_pipeline() -> int:
    print("\n=== 研究流水线（逐步执行，任一步失败则停止）===\n")
    rc = 0
    for key in PIPELINE_KEYS:
        entry = KEY_TO_ENTRY[key]
        print(f"--- 步骤: {entry.title} [{key}] ---")
        rc = _run_entry(entry)
        if rc != 0:
            print(f"!! 步骤 [{key}] 失败 (exit={rc})，流水线中止")
            return rc
    print("\n=== 研究流水线完成 ===")
    print("研究产出位于 research/reports/。进入日常仿真前请先检查研究、回测和审计结果。")
    print("日常顺序: morning（08:30）→ open_execute（09:31）→ monitor/eod")
    return 0


def _run_realtime_interactive() -> int:
    codes = input("股票代码 (逗号分隔，直接回车=用配置股票池): ").strip()
    extra = ["--codes", codes] if codes else []
    return _run_entry(KEY_TO_ENTRY["realtime"], extra=extra)


def interactive_loop() -> int:
    while True:
        _print_menu()
        choice = input("\n请选择: ").strip()
        resolved = _resolve_choice(choice)
        if resolved is None:
            print("再见。")
            return 0
        if resolved == "invalid":
            continue
        if resolved == "pipeline":
            _run_pipeline()
            input("\n按回车返回菜单...")
            continue
        if resolved == "realtime_interactive":
            _run_realtime_interactive()
            input("\n按回车返回菜单...")
            continue
        if isinstance(resolved, Entry):
            if resolved.key == "emergency":
                confirm = input("确认执行紧急停盘模板? 输入 yes: ").strip().lower()
                if confirm != "yes":
                    print("已取消")
                    continue
            _run_entry(resolved)
            input("\n按回车返回菜单...")
    return 0


def _list_entries() -> None:
    number_by_key = {key: i for i, key in enumerate(MENU_ORDER, start=1)}
    for section, keys in MENU_SECTIONS:
        print(f"\n[{section}]")
        for key in keys:
            e = KEY_TO_ENTRY[key]
            dep = " [deprecated]" if e.deprecated else ""
            print(f"{number_by_key[key]:2d}  {e.key:16s}{dep}  {e.title}")
            print(f"    {e.script.relative_to(ROOT)}")
            if e.hint:
                print(f"    {e.hint}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="量化系统统一启动器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例: python start.py --run morning\n"
            "      python start.py --run open_execute\n"
            "      python start.py --pipeline"
        ),
    )
    parser.add_argument("--list", action="store_true", help="列出所有入口及编号")
    parser.add_argument(
        "--run",
        metavar="KEY_OR_NUM",
        help="运行指定入口（编号 1-N 或 key，如 morning、fetch）",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="运行回测流水线: fetch_research → research → backtest → paper_full",
    )
    parser.add_argument(
        "extra",
        nargs=argparse.REMAINDER,
        help="传给目标脚本的额外参数（放在 --run 之后，前加 --）",
    )
    args = parser.parse_args(argv)

    if args.list:
        _list_entries()
        return 0

    if args.pipeline:
        return _run_pipeline()

    if args.run:
        token = args.run.strip().lower()
        entry: Entry | None = None
        if token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(MENU_ORDER):
                entry = KEY_TO_ENTRY[MENU_ORDER[idx - 1]]
        else:
            entry = KEY_TO_ENTRY.get(token)
        if entry is None:
            print(f"!! 未知入口: {args.run}，使用 --list 查看")
            return 1
        extra = [a for a in args.extra if a != "--"]
        return _run_entry(entry, extra=extra or None)

    return interactive_loop()


if __name__ == "__main__":
    raise SystemExit(main())
