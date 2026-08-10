"""用冻结 CSV 期望值验证外部候选本地公式适配器。"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

import pandas as pd

try:
    from ._common import RESEARCH_ROOT
except ImportError:
    from _common import RESEARCH_ROOT

from quant.factors.external import (
    load_external_factor_catalog,
    verify_candidate_formula_fixture,
    write_immutable_evidence_json,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="比较白名单本地适配器与冻结公式期望值，不执行上游代码",
    )
    parser.add_argument("--factor-ref", required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=RESEARCH_ROOT / "config" / "external_factors.yaml",
    )
    parser.add_argument("--rtol", type=float, default=1e-10)
    parser.add_argument("--atol", type=float, default=1e-12)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def _safe(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("._")
    return result or "unknown"


def main() -> None:
    args = _arguments()
    fixture = pd.read_csv(args.fixture)
    catalog = load_external_factor_catalog(args.catalog)
    verification = verify_candidate_formula_fixture(
        fixture,
        catalog,
        factor_ref=args.factor_ref,
        rtol=args.rtol,
        atol=args.atol,
    )
    report = verification.report
    output = args.output or (
        RESEARCH_ROOT
        / "reports"
        / "candidates"
        / "formula"
        / (
            f"{_safe(report['current_factor_ref'])}__"
            f"{report['fixture_sha256'][:12]}.json"
        )
    )
    output_path, created = write_immutable_evidence_json(
        output,
        report,
        runtime_fields=("compute_seconds",),
    )
    print(
        f"{report['subject']} 公式夹具："
        f"{'通过' if verification.passed else '失败'}，"
        f"行数={report['fixture_rows']}，"
        f"evidence_hash={report['evidence_hash']}"
    )
    print(f"      {output_path}（{'新建' if created else '复用同哈希证据'}）")
    print("未执行上游代码，未绑定适配器，也未修改正式策略。")
    if not verification.passed:
        raise RuntimeError(
            "候选公式夹具验证失败: " + ", ".join(report["issues"])
        )


if __name__ == "__main__":
    main()
