"""仿真盘日更（薄封装 → quant.features.paper_trading）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.features.paper_trading import run_paper_daily_update


def main() -> int:
    return run_paper_daily_update()


if __name__ == "__main__":
    raise SystemExit(main())
