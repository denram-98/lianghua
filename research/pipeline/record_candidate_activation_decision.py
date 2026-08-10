"""把人工 imported→computable 决定记录为可审计证据。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

try:
    from ._common import RESEARCH_ROOT
except ImportError:
    from _common import RESEARCH_ROOT

from quant.factors.external import build_computable_activation_decision
from quant.factors.external.evidence import write_once_evidence_json


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="记录候选 computable 人工决定")
    parser.add_argument("--decision", choices=("approve", "reject"), required=True)
    parser.add_argument("--decided-by", required=True)
    parser.add_argument("--rationale", required=True)
    parser.add_argument(
        "--readiness",
        type=Path,
        required=True,
        help="明确指定本次因子级不可变 readiness 证据",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="默认按 readiness 中的 current_factor_ref 写入一次性决定",
    )
    return parser.parse_args()


def _default_output_path(readiness: dict) -> Path:
    factor_ref = readiness.get("current_factor_ref")
    if not isinstance(factor_ref, str) or "@" not in factor_ref:
        raise ValueError("readiness current_factor_ref is missing")
    safe_ref = re.sub(
        r"[^A-Za-z0-9._-]+",
        "_",
        factor_ref.replace("@", "__"),
    ).strip("._")
    return (
        RESEARCH_ROOT
        / "reports"
        / "candidates"
        / "activation"
        / f"{safe_ref}.decision.json"
    )


def main() -> None:
    args = _arguments()
    readiness = json.loads(args.readiness.read_text(encoding="utf-8"))
    record = build_computable_activation_decision(
        readiness_report=readiness,
        decision=args.decision,
        decided_by=args.decided_by,
        rationale=args.rationale,
    )
    output = args.output or _default_output_path(readiness)
    write_once_evidence_json(output, record)
    print(f"人工决定：{record['decision']}，evidence_hash={record['evidence_hash']}")
    print(f"      {output}")
    print("该记录只授予目录激活，不会自动修改目录或正式策略。")


if __name__ == "__main__":
    main()
