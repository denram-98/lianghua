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
from quant.data.fetchers.tushare_source import resolve_tushare_token
from quant.data.proxy_policy import bypass_proxy_enabled, domestic_network_session
from quant.data.tushare_financials import (
    FINANCIAL_COLUMNS,
    enrich_prices_with_financials,
    needs_financial_enrich,
)

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="补全 prices.parquet 财务指标")
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略已有财务列，强制重新拉取 fina_indicator",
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

    token = resolve_tushare_token(cfg.get("tushare_token"))
    if not token:
        raise SystemExit("需要配置 TUSHARE_TOKEN（环境变量或 config/data.yaml）")

    fnc = cfg.get("financial") or {}
    lag = int(fnc.get("announcement_lag_days", 1))
    start = cfg.get("start", "2022-01-01")

    df = __import__("pandas").read_parquet(out_file)
    if not args.force and not needs_financial_enrich(df):
        logger.info("财务列已完整，跳过（加 --force 可重拉）")
        return

    codes = sorted(df["code"].astype(str).unique())
    logger.info("补全财务指标: %d 只, 自 %s -> %s", len(codes), start, out_file)

    with domestic_network_session(enabled=bypass_proxy_enabled(cfg)):
        out = enrich_prices_with_financials(
            df,
            codes,
            start_date=start,
            token=token,
            announcement_lag_days=lag,
        )

    out.to_parquet(out_file, index=False)
    recent = out[out["date"] == out["date"].max()]
    for col in FINANCIAL_COLUMNS:
        if col in out.columns:
            n = int(recent[col].notna().sum())
            logger.info("  %s: %d/%d 有值（最近交易日）", col, n, len(recent))
    logger.info("已写入 %s (%d 行)", out_file, len(out))
    print(f"\n已保存: {out_file}")


if __name__ == "__main__":
    main()
