"""只读审计外部候选因子使用的研究行情缓存与来源证据。"""
from __future__ import annotations

import argparse
from pathlib import Path

try:
    from ._common import REPO_ROOT, RESEARCH_ROOT
except ImportError:
    from _common import REPO_ROOT, RESEARCH_ROOT

from quant.data import audit_coverage_cache
from quant.ops.run_safety import atomic_write_json


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="审计候选因子研究缓存的来源和 manifest 绑定",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=(
            REPO_ROOT / "data" / "prices_baostock" / "prices_pit.parquet"
        ),
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=(
            REPO_ROOT
            / "data"
            / "prices_baostock"
            / "prices_pit.coverage.json"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            RESEARCH_ROOT
            / "reports"
            / "data_quality"
            / "candidate_cache_audit.json"
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    report = audit_coverage_cache(
        args.cache,
        manifest_path=args.manifest,
    )
    atomic_write_json(args.output, report)
    print(f"缓存审计报告: {args.output}")
    print(f"可完成缓存绑定: {report['finalization_eligible']}")
    print(f"可用于可信研究: {report['trusted_for_research']}")
    if report["issues"]:
        print("问题: " + "; ".join(report["issues"]))
    if not report["trusted_for_research"]:
        raise RuntimeError(
            "研究缓存不可用于 Candidate Bench；请通过正式抓取流程重建，"
            "禁止手工补写 price_source 或 status_source。"
        )


if __name__ == "__main__":
    main()
