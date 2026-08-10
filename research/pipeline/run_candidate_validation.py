"""外部候选因子本地校验入口。

运行：
    python research/pipeline/run_candidate_validation.py
"""
from __future__ import annotations

import argparse
from pathlib import Path

try:
    from ._common import (
        RESEARCH_ROOT,
        build_tradable_universe,
        load_candidate_membership,
        load_experiment,
        load_prices,
    )
except ImportError:
    from _common import (
        RESEARCH_ROOT,
        build_tradable_universe,
        load_candidate_membership,
        load_experiment,
        load_prices,
    )

from quant.data.resample import require_daily_prices
from quant.factors.external import (
    attach_pit_membership_context,
    load_external_factor_catalog,
)
from quant.factors.external.validation import (
    validate_external_candidates,
    write_external_candidate_validation,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="校验与正式策略隔离的外部候选因子",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--factor-ref",
        action="append",
        dest="factor_refs",
        help="只校验指定 factor_ref，可重复使用",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "validation",
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    print("[1/3] 加载研究日线与外部候选目录 ...")
    experiment = load_experiment()
    prices = build_tradable_universe(
        load_prices(
            require_pit_membership=False,
            attach_financials=False,
        )
    )
    membership = load_candidate_membership(experiment)
    prices, context_report = attach_pit_membership_context(
        prices,
        membership,
        strict=True,
    )
    require_daily_prices(prices, context="外部候选因子校验")
    catalog = load_external_factor_catalog(args.catalog)

    print("[2/3] 计算候选并执行确定性、时间安全与数值门禁 ...")
    report, inventory, values = validate_external_candidates(
        prices,
        catalog,
        factor_refs=args.factor_refs,
        eligible_pairs=membership,
        calculation_context=context_report,
    )

    print("[3/3] 写出可复现校验证据 ...")
    paths = write_external_candidate_validation(
        args.output_dir,
        report=report,
        inventory=inventory,
        values=values,
    )
    for path in paths:
        print(f"      {path}")
    if report["status"] != "validated":
        raise RuntimeError(
            "外部候选校验失败: " + "; ".join(report["issues"])
        )
    print(
        f"候选校验通过：{len(report['factor_refs'])} 个因子，"
        f"evidence_hash={report['evidence_hash']}"
    )


if __name__ == "__main__":
    main()
