"""检查 prices.parquet 元数据与财务是否需补全。

用法: python scripts/check_cache_health.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from quant.common.config import get_repo_root, load_data_config
from quant.data.metadata import metadata_needs_refresh
from quant.data.financials import (
    FINANCIAL_COLUMNS,
    FINANCIAL_LINEAGE_COLUMNS,
    latest_financial_coverage,
    needs_financial_enrich,
)


def main() -> int:
    cfg = load_data_config()
    out_cfg = cfg.get("output", {})
    path = get_repo_root() / out_cfg.get("dir", "data/prices") / out_cfg.get(
        "filename", "prices.parquet"
    )
    if not path.exists():
        print(f"未找到: {path}")
        return 1

    df = pd.read_parquet(path)
    d = df[df["date"] == df["date"].max()]
    latest = d["date"].iloc[0].date()

    print(f"文件: {path}")
    print(f"行数: {len(df):,}  股票: {df['code'].nunique()}  最近交易日: {latest}\n")

    print("=== 元数据 ===")
    meta_bad = metadata_needs_refresh(df)
    unk = (d["industry"].fillna("UNKNOWN") == "UNKNOWN").mean()
    st_n = int(d["is_st"].sum()) if "is_st" in d.columns else 0
    adj_flat = bool((d["adj_factor"].fillna(1) == 1).all()) if "adj_factor" in d.columns else True
    print(f"需要补全: {meta_bad}")
    print(f"  industry=UNKNOWN: {unk:.1%}")
    print(f"  is_st=True: {st_n} 只")
    print(f"  adj_factor 全为 1: {adj_flat}")
    if meta_bad:
        print("  → 建议: python scripts/fetch_market_data.py  （菜单 1，勿加 --morning）")

    print("\n=== 财务 ===")
    fin_bad = needs_financial_enrich(df)
    print(f"需要补全: {fin_bad}")
    print(f"  策略指标覆盖率: {latest_financial_coverage(df):.1%}")
    for col in FINANCIAL_COLUMNS:
        if col in df.columns:
            n = int(d[col].notna().sum())
            print(f"  {col}: {n}/{len(d)} 有值")
        else:
            print(f"  {col}: 列不存在")
    for col in FINANCIAL_LINEAGE_COLUMNS:
        print(f"  {col}: {'存在' if col in df.columns else '列不存在'}")
    if fin_bad:
        print("  → 建议: python scripts/enrich_financials.py")

    if not meta_bad and not fin_bad:
        print("\n结论: 元数据与财务均可用，盘前只需 8 [morning]。")
        return 0
    print("\n结论: 见上方建议补全后再跑 morning。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
