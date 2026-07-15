"""开盘调仓执行（09:30 前后，当日开盘价）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.features.paper_trading import run_open_execute


def main() -> int:
    return run_open_execute()


if __name__ == "__main__":
    raise SystemExit(main())
