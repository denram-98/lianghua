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
        "fetch_membership",
        "逐交易日构建指数 PIT 历史成分证据",
        SCRIPTS / "fetch_index_membership.py",
        hint="断点续跑；输出 membership.parquet + 哈希收据",
    ),
    Entry(
        "fetch",
        "构建研究历史缓存与 coverage 清单",
        SCRIPTS / "fetch_historical.py",
        hint="产出 prices.parquet + prices.coverage.json；正式入口据此检查完整性",
    ),
    Entry(
        "research",
        "严格因子研究与 Alpha Bench",
        PIPELINE / "run_research.py",
        hint="coverage/PIT、Zoo/假设、Bench/暴露/衰减均 fail-closed",
    ),
    Entry(
        "candidate_validate",
        "外部候选本地适配与时间安全校验",
        PIPELINE / "run_candidate_validation.py",
        hint="只验证 candidate；不读取或修改正式策略",
    ),
    Entry(
        "candidate_data_audit",
        "外部候选研究缓存来源审计",
        PIPELINE / "audit_candidate_data.py",
        hint="只读核对 price_source、manifest 和缓存 SHA-256；不自动补来源",
    ),
    Entry(
        "candidate_discover",
        "从固定上游checkout发现候选",
        PIPELINE / "discover_external_factors.py",
        hint="需传 --checkout；AST读取元数据，不执行上游代码",
    ),
    Entry(
        "candidate_source",
        "显式登记固定许可证与 NOTICE 的外部来源",
        PIPELINE / "onboard_candidate_source.py",
        hint="默认只生成计划；不发现、不导入因子，也不修改策略",
    ),
    Entry(
        "candidate_source_review",
        "从固定 checkout 生成未批准来源审查包",
        PIPELINE / "prepare_candidate_source_review.py",
        hint="自动固定 commit/LICENSE blob/NOTICE 哈希；绝不登记来源",
    ),
    Entry(
        "candidate_factor_review",
        "从固定 checkout 生成未批准因子审查包",
        PIPELINE / "prepare_candidate_factor_review.py",
        hint="固定候选文件 blob；不能直接用于发现、导入或策略",
    ),
    Entry(
        "candidate_factor_review_finalize",
        "将已签字因子审查转换为固定发现清单",
        PIPELINE / "finalize_candidate_factor_review.py",
        hint="要求来源已登记且只允许人工 review 字段变化；不自动发现或导入",
    ),
    Entry(
        "candidate_import",
        "显式导入固定发现草案为隔离候选",
        PIPELINE / "apply_candidate_import.py",
        hint="默认只生成计划；显式 --apply 仍保持 imported 且不可计算",
    ),
    Entry(
        "candidate_provenance_audit",
        "外部候选固定来源与许可证审计",
        PIPELINE / "audit_external_provenance.py",
        hint="传 SOURCE_ID=PATH 或 ATTRIBUTION_NAME=PATH；只读核对固定 Git blob",
    ),
    Entry(
        "candidate_activation_ready",
        "外部 imported 候选 computable 技术准备审查",
        PIPELINE / "prepare_candidate_activation.py",
        hint="只生成 readiness；需要 --factor-ref，绝不自动绑定或修改策略",
    ),
    Entry(
        "candidate_adapter_benchmark",
        "外部候选拟适配器真实性能预算",
        PIPELINE / "benchmark_candidate_adapter.py",
        hint="支持 imported 候选；只生成性能证据，不绑定适配器或修改策略",
    ),
    Entry(
        "candidate_formula_verify",
        "外部候选冻结期望值公式验证",
        PIPELINE / "verify_candidate_formula.py",
        hint="比较本地适配器与人工冻结 CSV；不执行上游代码或激活",
    ),
    Entry(
        "candidate_activation_decide",
        "记录外部候选 computable 人工决定",
        PIPELINE / "record_candidate_activation_decision.py",
        hint="绑定 readiness 哈希；只记决定，不自动绑定或修改策略",
    ),
    Entry(
        "candidate_activate",
        "显式应用外部候选 computable 激活事务",
        PIPELINE / "apply_candidate_activation.py",
        hint="默认只生成计划；需批准证据且显式 --apply，永不修改策略",
    ),
    Entry(
        "candidate_screen",
        "外部候选无收益标签预筛",
        PIPELINE / "run_candidate_screen.py",
        hint="覆盖/离散度/换手/重叠；不构成统计准入",
    ),
    Entry(
        "candidate_bench",
        "外部候选筛选与可信准入",
        PIPELINE / "run_candidate_bench.py",
        hint="校验→无标签筛选→Alpha Bench→暴露→衰退；永不自动晋升",
    ),
    Entry(
        "candidate_lifecycle",
        "用冻结 Bench 证据对账候选生命周期",
        PIPELINE / "reconcile_candidate_lifecycle.py",
        hint="默认只生成计划；显式 --apply 最高推进到 admission_evaluated",
    ),
    Entry(
        "candidate_promote",
        "外部候选人工晋升证据与决策记录",
        PIPELINE / "prepare_candidate_promotion.py",
        hint="只生成证据/决策记录；永不修改正式策略",
    ),
    Entry(
        "backtest",
        "可信日线历史回测",
        PIPELINE / "run_backtest.py",
        hint="hold_review；输出调仓、风险、衰减和组合偏差证据",
    ),
    Entry(
        "intraday",
        "5 分钟日内回测（独立分支）",
        PIPELINE / "run_intraday_backtest.py",
        hint="读取 experiment_intraday.yaml；不包含在 pipeline 中",
    ),
    Entry(
        "paper",
        "可信全历史仿真审计",
        PIPELINE / "run_paper.py",
        hint="输出 journal；正式证据与快照由 Run Card 冻结",
    ),
)
KEY_TO_ENTRY = {e.key: e for e in ENTRIES}
PIPELINE_KEYS = (
    "fetch_membership",
    "fetch",
    "research",
    "backtest",
    "paper",
)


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
        description="可信研究与回测子项目（正式入口采用 fail-closed）",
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
        print("任一 coverage/PIT/准入/风险/偏差门禁失败都会停止。")
        for key in PIPELINE_KEYS:
            print(f"\n--- {key}: {KEY_TO_ENTRY[key].title} ---")
            rc = _run(KEY_TO_ENTRY[key])
            if rc != 0:
                print(f"步骤 {key} 失败 (exit={rc})，流水线停止")
                print("先查 research/reports/data_quality/latest_coverage.json，")
                print("再查对应报告目录的 latest_run_card.json。")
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

    print("可信研究与回测子项目（与日常运维数据隔离）")
    print("正式入口采用 fail-closed；门禁失败不等于程序故障。\n")
    for e in ENTRIES:
        print(f"  {e.key:10s}  {e.title}")
    print("\n使用 --run KEY 执行单步，或使用 --pipeline 执行日线研究流水线。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
