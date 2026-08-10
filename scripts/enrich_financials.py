"""仅向已有 prices.parquet 补全财务指标列（不重新拉行情、不补元数据）。

用法:
    python scripts/enrich_financials.py
    python scripts/enrich_financials.py --force   # 即使列已存在也重拉
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.common.config import get_repo_root, load_data_config
from quant.data.proxy_policy import domestic_network_session
from quant.data.financials import (
    FINANCIAL_COLUMNS,
    enrich_prices_with_financials,
    latest_financial_coverage,
    needs_financial_enrich,
    write_financial_manifest,
)
from quant.data.fetchers.tushare_source import resolve_tushare_token

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="补全 prices.parquet 财务指标")
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略已有财务列，强制重新拉取 fina_indicator",
    )
    parser.add_argument(
        "--ops-only",
        action="store_true",
        help="仅刷新日常缓存标的，不合并研究缓存中的历史标的",
    )
    parser.add_argument(
        "--codes",
        default=None,
        help="仅刷新指定股票代码，逗号分隔；用于重试源端临时失败标的",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    cfg = load_data_config()
    out_cfg = cfg.get("output", {})
    out_file = get_repo_root() / out_cfg.get("dir", "data/prices") / out_cfg.get(
        "filename", "prices.parquet"
    )
    if not out_file.exists():
        raise SystemExit(f"未找到缓存: {out_file}，请先运行 fetch_market_data.py")

    fnc = cfg.get("financial") or {}
    token = resolve_tushare_token(cfg.get("tushare_token"))
    providers = tuple(fnc.get("providers", ["tushare", "akshare"]))
    lag = int(fnc.get("announcement_lag_days", 1))
    min_coverage = float(fnc.get("min_latest_coverage", 0.80))
    min_metrics = int(fnc.get("min_metrics_per_stock", 3))
    start = fnc.get("history_start", cfg.get("start", "2022-01-01"))
    panel_path = get_repo_root() / fnc.get(
        "panel_path", "data/financials/financial_snapshots.parquet"
    )
    if not token and "akshare" in providers:
        logger.info("未配置 TUSHARE_TOKEN，使用 AkShare/东方财富财务 Adapter")

    df = __import__("pandas").read_parquet(out_file)
    must_recover = needs_financial_enrich(df)
    if not args.force and not must_recover:
        logger.info("财务列已完整，跳过（加 --force 可重拉）")
        return

    requested_codes = {
        code.strip() for code in str(args.codes or "").split(",") if code.strip()
    }
    codes = requested_codes or set(df["code"].astype(str).unique())
    if not requested_codes and not args.ops_only:
        research_cache = get_repo_root() / "data/prices_baostock/prices_pit.parquet"
        if research_cache.exists():
            import pyarrow.parquet as pq
            import pyarrow.compute as pc

            parquet = pq.ParquetFile(research_cache)
            for index in range(parquet.metadata.num_row_groups):
                column = parquet.read_row_group(
                    index, columns=["code"]
                ).column("code")
                values = pc.unique(column).to_pylist()
                codes.update(str(code) for code in values)
    codes = sorted(codes)
    logger.info("补全财务指标: %d 只, 自 %s -> %s", len(codes), start, out_file)

    with domestic_network_session(enabled=bool(fnc.get("bypass_proxy", False))):
        out = enrich_prices_with_financials(
            df,
            codes,
            start_date=start,
            token=token,
            announcement_lag_days=lag,
            providers=providers,
            min_latest_coverage=min_coverage,
            min_metrics_per_stock=min_metrics,
            strict=must_recover,
            panel_cache_path=panel_path,
        )

    out.to_parquet(out_file, index=False)
    coverage = latest_financial_coverage(
        out, min_metrics_per_stock=min_metrics
    )
    write_financial_manifest(
        out_file, providers=providers, coverage=coverage
    )
    logger.info("共享 Financial Snapshot: %s", panel_path)
    recent = out[out["date"] == out["date"].max()]
    for col in FINANCIAL_COLUMNS:
        if col in out.columns:
            n = int(recent[col].notna().sum())
            logger.info("  %s: %d/%d 有值（最近交易日）", col, n, len(recent))
    logger.info("已写入 %s (%d 行)", out_file, len(out))
    logger.info("最新截面财务覆盖率 %.1f%%", coverage * 100)
    print(f"\n已保存: {out_file}")


if __name__ == "__main__":
    main()
