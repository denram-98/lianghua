"""拉取真实 A 股行情并缓存为 parquet（供 CSVLoader / final work 使用）。



用法:

    python scripts/fetch_market_data.py

    python scripts/fetch_market_data.py --universe custom --codes 600519,000001

    python scripts/fetch_market_data.py --max-stocks 30 --force

    python scripts/fetch_market_data.py --config config/data.baostock.yaml --force

"""

from __future__ import annotations



import argparse

import logging

import sys

from pathlib import Path



ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))



from quant.common.config import get_repo_root, load_yaml

from quant.data import clean_prices

from quant.features.data_ingestion import build_real_data_loader_from_data_cfg



logger = logging.getLogger(__name__)





def main() -> None:

    parser = argparse.ArgumentParser(description="拉取 A 股日线并缓存")

    parser.add_argument("--universe", default=None, help="csi300/csi500/custom")

    parser.add_argument("--codes", default=None, help="custom 时逗号分隔代码")

    parser.add_argument("--start", default=None)

    parser.add_argument("--end", default=None)

    parser.add_argument("--max-stocks", type=int, default=None)

    parser.add_argument("--force", action="store_true", help="忽略已有缓存，全量重拉整个股票池")

    parser.add_argument(
        "--no-incremental",
        action="store_true",
        help="禁用增量更新（有缓存时不补最新交易日 K 线）",
    )
    parser.add_argument(
        "--through-today",
        action="store_true",
        help="增量补到日历当日（收盘后手工拉数；默认盘前只补上一已收盘交易日）",
    )
    parser.add_argument(
        "--no-financials",
        action="store_true",
        help="跳过财务指标 enrichment（fina_indicator → roe/净利率等）",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="data 配置文件路径（默认 config/data.yaml）",
    )
    parser.add_argument(
        "--morning",
        action="store_true",
        help="盘前轻量模式：仅增量 K 线，跳过元数据/财务全量补全（morning 编排默认）",
    )

    args = parser.parse_args()



    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logger.info("fetch_market_data 启动...")

    cfg_path = Path(args.config) if args.config else ROOT / "config" / "data.yaml"
    if not cfg_path.is_absolute():
        cfg_path = ROOT / cfg_path
    cfg = load_yaml(cfg_path)
    if not cfg:
        raise SystemExit(f"配置文件不存在或为空: {cfg_path}")

    out_cfg = cfg.get("output", {})

    out_file = ROOT / out_cfg.get("dir", "data/prices") / out_cfg.get("filename", "prices.parquet")



    codes = None

    if args.codes:

        codes = [c.strip() for c in args.codes.split(",") if c.strip()]



    loader = build_real_data_loader_from_data_cfg(
        cfg,
        universe=args.universe,
        codes=codes,
        max_stocks=args.max_stocks,
        use_cache_if_exists=not args.force,
        force_refresh=args.force,
        morning_mode=args.morning,
    )

    if args.no_incremental:

        loader.incremental_update = False

    if args.through_today:

        loader.incremental_through_signal_day = False

    if args.no_financials:

        loader.enrich_financials = False



    start = args.start or cfg.get("start", "2022-01-01")

    end = args.end or cfg.get("end")



    if args.morning:
        logger.info(
            "盘前轻量拉数：仅补上一交易日 K 线，跳过元数据/财务全量补全"
        )
    logger.info("拉取 start=%s end=%s -> %s", start, end, out_file)

    prices = loader.load_prices(start, end)

    prices = clean_prices(prices)

    try:
        from quant.data.fetchers.baostock_source import baostock_logout

        baostock_logout()
    except Exception:
        pass

    logger.info(

        "完成: %d 行, %d 只股票, %s ~ %s",

        len(prices),

        prices["code"].nunique(),

        prices["date"].min(),

        prices["date"].max(),

    )

    print(f"\n已保存: {out_file}")
    bar_freq = str(cfg.get("fetcher", {}).get("bar_frequency", "d"))
    if "baostock" in cfg.get("sources", []):
        if bar_freq != "d":
            print(
                f"已拉取 BaoStock {bar_freq} 分钟线；回测读入时自动聚合为日线"
                "（experiment.yaml → aggregate_intraday_to_daily: true）"
            )
        print(
            "回测用法: research/config/experiment.yaml 设置 "
            "loader: csv 且 csv_dir 指向上方 output.dir"
        )
    else:
        print("下一步: 在 final work/config/experiment.yaml 设置 loader: csv（日常运维）")





if __name__ == "__main__":

    main()

