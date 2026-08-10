"""量化系统统一启动器 — 研究、回测与日常仿真运维入口。

用法:
    python start.py              # 交互菜单
    python start.py --list       # 列出所有入口
    python start.py --run KEY    # 按 key 运行（推荐，编号可能随菜单更新）
    python start.py --run morning
    python start.py --pipeline   # 严格研究流水线（任一可信门禁失败即停止）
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
        "fetch_membership",
        "逐交易日构建指数 PIT 历史成分证据",
        RESEARCH_SCRIPTS / "fetch_index_membership.py",
        hint="断点续跑；输出 membership.parquet + 哈希收据",
    ),
    Entry(
        "fetch_research",
        "构建研究历史缓存与 coverage 清单",
        RESEARCH_SCRIPTS / "fetch_historical.py",
        hint="BaoStock 日线 PIT 历史；产出 prices_pit.parquet + prices_pit.coverage.json",
    ),
    Entry(
        "realtime",
        "拉取实时行情快照",
        SCRIPTS / "fetch_realtime_quotes.py",
        hint="可加 --codes 600519,000001",
    ),
    Entry("token", "检查 Tushare Token", SCRIPTS / "_check_tushare_token.py"),
    # --- 研究 / 回测（research 子项目）---
    Entry(
        "research",
        "严格因子研究与 Alpha Bench",
        RESEARCH_PIPELINE / "run_research.py",
        hint="coverage/PIT → Alpha Zoo/假设 → Alpha Bench/暴露/衰减；失败即停止",
    ),
    Entry(
        "candidate_validate",
        "外部候选本地适配与时间安全校验",
        RESEARCH_PIPELINE / "run_candidate_validation.py",
        hint="只验证 candidate；不读取或修改正式策略",
    ),
    Entry(
        "candidate_data_audit",
        "外部候选研究缓存来源审计",
        RESEARCH_PIPELINE / "audit_candidate_data.py",
        hint="只读核对 price_source、manifest 和缓存 SHA-256；不自动补来源",
    ),
    Entry(
        "candidate_discover",
        "从固定上游checkout发现候选",
        RESEARCH_PIPELINE / "discover_external_factors.py",
        hint="需传 --checkout；AST读取元数据，不执行上游代码",
    ),
    Entry(
        "candidate_source",
        "显式登记固定许可证与 NOTICE 的外部来源",
        RESEARCH_PIPELINE / "onboard_candidate_source.py",
        hint="默认只生成计划；不发现、不导入因子，也不修改策略",
    ),
    Entry(
        "candidate_source_review",
        "从固定 checkout 生成未批准来源审查包",
        RESEARCH_PIPELINE / "prepare_candidate_source_review.py",
        hint="自动固定 commit/LICENSE blob/NOTICE 哈希；绝不登记来源",
    ),
    Entry(
        "candidate_factor_review",
        "从固定 checkout 生成未批准因子审查包",
        RESEARCH_PIPELINE / "prepare_candidate_factor_review.py",
        hint="固定候选文件 blob；不能直接用于发现、导入或策略",
    ),
    Entry(
        "candidate_factor_review_finalize",
        "将已签字因子审查转换为固定发现清单",
        RESEARCH_PIPELINE / "finalize_candidate_factor_review.py",
        hint="要求来源已登记且只允许人工 review 字段变化；不自动发现或导入",
    ),
    Entry(
        "candidate_import",
        "显式导入固定发现草案为隔离候选",
        RESEARCH_PIPELINE / "apply_candidate_import.py",
        hint="默认只生成计划；显式 --apply 仍保持 imported 且不可计算",
    ),
    Entry(
        "candidate_provenance_audit",
        "外部候选固定来源与许可证审计",
        RESEARCH_PIPELINE / "audit_external_provenance.py",
        hint="传 SOURCE_ID=PATH 或 ATTRIBUTION_NAME=PATH；只读核对固定 Git blob",
    ),
    Entry(
        "candidate_activation_ready",
        "外部 imported 候选 computable 技术准备审查",
        RESEARCH_PIPELINE / "prepare_candidate_activation.py",
        hint="只生成 readiness；需要 --factor-ref，绝不自动绑定或修改策略",
    ),
    Entry(
        "candidate_adapter_benchmark",
        "外部候选拟适配器真实性能预算",
        RESEARCH_PIPELINE / "benchmark_candidate_adapter.py",
        hint="支持 imported 候选；只生成性能证据，不绑定适配器或修改策略",
    ),
    Entry(
        "candidate_formula_verify",
        "外部候选冻结期望值公式验证",
        RESEARCH_PIPELINE / "verify_candidate_formula.py",
        hint="比较本地适配器与人工冻结 CSV；不执行上游代码或激活",
    ),
    Entry(
        "candidate_activation_decide",
        "记录外部候选 computable 人工决定",
        RESEARCH_PIPELINE / "record_candidate_activation_decision.py",
        hint="绑定 readiness 哈希；只记决定，不自动绑定或修改策略",
    ),
    Entry(
        "candidate_activate",
        "显式应用外部候选 computable 激活事务",
        RESEARCH_PIPELINE / "apply_candidate_activation.py",
        hint="默认只生成计划；需批准证据且显式 --apply，永不修改策略",
    ),
    Entry(
        "candidate_screen",
        "外部候选无收益标签预筛",
        RESEARCH_PIPELINE / "run_candidate_screen.py",
        hint="覆盖/离散度/换手/重叠；不构成统计准入",
    ),
    Entry(
        "candidate_bench",
        "外部候选筛选与可信准入",
        RESEARCH_PIPELINE / "run_candidate_bench.py",
        hint="校验→无标签筛选→Alpha Bench→暴露→衰退；永不自动晋升",
    ),
    Entry(
        "candidate_lifecycle",
        "用冻结 Bench 证据对账候选生命周期",
        RESEARCH_PIPELINE / "reconcile_candidate_lifecycle.py",
        hint="默认只生成计划；显式 --apply 最高推进到 admission_evaluated",
    ),
    Entry(
        "candidate_promote",
        "外部候选人工晋升证据与决策记录",
        RESEARCH_PIPELINE / "prepare_candidate_promotion.py",
        hint="只生成证据/决策记录；永不修改正式策略",
    ),
    Entry(
        "backtest",
        "可信日线历史回测",
        RESEARCH_PIPELINE / "run_backtest.py",
        hint="hold_review 回放；生成 Rebalance Notes、Risk X-Ray、衰减与组合偏差",
    ),
    Entry("intraday", "日内回测（5 分钟）", RESEARCH_PIPELINE / "run_intraday_backtest.py"),
    Entry(
        "check_health",
        "检查日常缓存元数据与财务",
        SCRIPTS / "check_cache_health.py",
        hint="仅检查 data/prices；研究 coverage 由正式研究入口自行 fail-closed",
    ),
    Entry(
        "enrich_financials",
        "构建共享 PIT 财务快照",
        SCRIPTS / "enrich_financials.py",
        hint="供日常与研究标的使用；写入 data/financials/financial_snapshots.parquet",
    ),
    Entry(
        "paper_full",
        "可信全历史仿真审计 (建议周频)",
        RESEARCH_PIPELINE / "run_paper.py",
        hint="生成 Run Card、调仓说明、风险透视、衰减与三层组合偏差",
    ),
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
        "可信研究与回测（严格门禁）",
        (
            "fetch_membership",
            "fetch_research",
            "candidate_source_review",
            "candidate_discover",
            "candidate_source",
            "candidate_factor_review",
            "candidate_factor_review_finalize",
            "candidate_import",
            "candidate_provenance_audit",
            "candidate_formula_verify",
            "candidate_adapter_benchmark",
            "candidate_activation_ready",
            "candidate_activation_decide",
            "candidate_activate",
            "candidate_data_audit",
            "candidate_validate",
            "candidate_screen",
            "candidate_bench",
            "candidate_lifecycle",
            "candidate_promote",
            "research",
            "backtest",
            "intraday",
            "paper_full",
        ),
    ),
    (
        "数据检查与运维工具",
        ("realtime", "token", "check_health", "enrich_financials", "win_tasks", "emergency"),
    ),
    ("兼容入口（不建议新流程使用）", ("daily_prep", "checklist")),
)
MENU_ORDER = [key for _, keys in MENU_SECTIONS for key in keys]

# 回测研究一条龙（research 子项目）
PIPELINE_KEYS = (
    "fetch_membership",
    "fetch_research",
    "research",
    "backtest",
    "paper_full",
)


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
    print("  正式研究会 fail-closed；失败不等于程序故障。")
    print("  先查 research/reports/data_quality/latest_coverage.json")
    print("  再查对应报告目录的 latest_run_card.json。")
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
    print("  p. 严格研究流水线: 历史+coverage → Alpha Bench → 回测 → 仿真审计")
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
    print("\n=== 严格研究流水线（逐步执行，任一可信门禁失败即停止）===\n")
    rc = 0
    for key in PIPELINE_KEYS:
        entry = KEY_TO_ENTRY[key]
        print(f"--- 步骤: {entry.title} [{key}] ---")
        rc = _run_entry(entry)
        if rc != 0:
            print(f"!! 步骤 [{key}] 失败 (exit={rc})，流水线中止")
            print("   先查 research/reports/data_quality/latest_coverage.json，")
            print("   再查对应报告目录的 latest_run_card.json 与已冻结产物。")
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
            "      python start.py --pipeline\n"
            "说明: 正式研究采用 fail-closed；门禁失败时先检查 coverage 与 Run Card。"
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
        help="运行严格研究流水线（任一 coverage/PIT/准入/风险/偏差门禁失败即停止）",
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
