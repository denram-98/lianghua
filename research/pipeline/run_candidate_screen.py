"""外部候选因子的本地校验与无收益标签预筛。

该入口使用权威 PIT membership 上下文执行工程筛选，但不读取收益标签；
其结果不构成统计准入，也不能晋升候选。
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
    from .run_candidate_bench import load_candidate_policy
except ImportError:
    from _common import (
        RESEARCH_ROOT,
        build_tradable_universe,
        load_candidate_membership,
        load_experiment,
        load_prices,
    )
    from run_candidate_bench import load_candidate_policy

from quant.data.resample import require_daily_prices
from quant.factors.external import (
    attach_pit_membership_context,
    load_external_factor_catalog,
)
from quant.factors.external.screening import (
    CandidateScreenPolicy,
    screen_external_candidates,
)
from quant.factors.external.validation import validate_external_candidates


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="无收益标签的外部候选因子预筛",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument(
        "--policy",
        type=Path,
        default=RESEARCH_ROOT / "config" / "candidate_factors.yaml",
    )
    parser.add_argument(
        "--factor-ref",
        action="append",
        dest="factor_refs",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RESEARCH_ROOT / "reports" / "candidates" / "screening",
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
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
    require_daily_prices(prices, context="外部候选预筛")
    catalog = load_external_factor_catalog(args.catalog)
    policy = load_candidate_policy(args.policy)

    print("[1/2] 计算并校验候选信号 ...")
    validation, inventory, values = validate_external_candidates(
        prices,
        catalog,
        factor_refs=args.factor_refs,
        eligible_pairs=membership,
        calculation_context=context_report,
    )
    if validation["status"] != "validated":
        raise RuntimeError(
            "候选本地校验失败: " + "; ".join(validation["issues"])
        )

    print("[2/2] 执行无收益标签预筛并写出证据 ...")
    result = screen_external_candidates(
        values,
        factor_metadata=inventory,
        policy=CandidateScreenPolicy(**policy["screening"]),
        catalog_hash=catalog.snapshot()["catalog_hash"],
        validation_evidence_hash=validation["evidence_hash"],
    )
    paths = result.write(args.output_dir)
    for path in paths:
        print(f"      {path}")
    failed = result.factors.loc[
        ~result.factors["state"].eq("screened_in"),
        "factor_ref",
    ].astype(str)
    if len(failed):
        raise RuntimeError("候选预筛未通过: " + ", ".join(failed))
    print(
        f"预筛通过：{len(result.screened_factor_columns)} 个候选；"
        "该结果不构成 Alpha Bench 准入。"
    )


if __name__ == "__main__":
    main()
