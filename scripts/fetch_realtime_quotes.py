"""拉取实时行情快照（多源优先级+熔断+补字段）。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.common.config import load_data_config
from quant.data import resolve_universe
from quant.features.data_ingestion import build_realtime_from_data_config


def main() -> None:
    parser = argparse.ArgumentParser(description="拉取实时行情快照")
    parser.add_argument("--codes", default=None, help="逗号分隔代码，如 600519,000001")
    parser.add_argument("--universe", default=None, help="csi300/csi500/custom")
    parser.add_argument("--max-stocks", type=int, default=None)
    args = parser.parse_args()

    cfg = load_data_config()
    universe = args.universe or cfg.get("universe", "csi300")
    if args.codes:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    elif universe == "custom":
        codes = cfg.get("codes") or []
    else:
        codes = resolve_universe(universe, max_stocks=args.max_stocks or cfg.get("max_stocks"))

    manager = build_realtime_from_data_config(cfg)
    quotes = manager.get_quotes(codes)
    out = pd.DataFrame([q.to_dict() for q in quotes])
    out_dir = ROOT / "reports" / "realtime"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "quotes.csv"
    out.to_csv(out_file, index=False)
    print(f"已保存 {len(out)} 条 → {out_file}")


if __name__ == "__main__":
    main()
