"""报告生成：把回测结果保存到 reports/ 目录。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .performance import performance_summary


def write_report(
    result,
    *,
    out_dir: str | Path,
    name: str,
    extra: dict | None = None,
) -> Path:
    """把 BacktestResult 写到 out_dir/name/ 下，生成：
        - summary.csv  (绩效指标)
        - nav.csv      (净值序列)
        - turnover.csv (换手)
        - trades.csv   (交易明细)
        - report.md    (人类可读概要)
    """
    out_dir = Path(out_dir)
    target = out_dir / name
    target.mkdir(parents=True, exist_ok=True)

    summary = performance_summary(result.daily_returns, name=name)
    summary.to_csv(target / "summary.csv", header=True)
    result.nav.to_csv(target / "nav.csv", header=["nav"])
    result.turnover.to_csv(target / "turnover.csv", header=["turnover"])
    if not result.trades.empty:
        result.trades.to_csv(target / "trades.csv", index=False)

    lines = [f"# 回测报告: {name}", ""]
    lines.append("## 绩效指标")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    for k, v in summary.items():
        lines.append(f"| {k} | {v:.4f} |" if isinstance(v, float) else f"| {k} | {v} |")
    lines.append("")
    if result.metadata:
        lines.append("## 元数据")
        lines.append("")
        for k, v in result.metadata.items():
            lines.append(f"- {k}: {v}")
        lines.append("")
    if extra:
        lines.append("## 备注")
        lines.append("")
        for k, v in extra.items():
            lines.append(f"- **{k}**: {v}")
    (target / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return target
