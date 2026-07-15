"""回测子项目专用：拉取 BaoStock 5 分钟历史并写入 data/prices_baostock。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "research" / "config" / "data.yaml"


def main() -> None:
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "fetch_market_data.py"),
        "--config",
        str(CONFIG),
        *sys.argv[1:],
    ]
    raise SystemExit(subprocess.call(cmd, cwd=str(ROOT)))


if __name__ == "__main__":
    main()
