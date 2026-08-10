"""研究专用：按 research/config/data.yaml 构建 BaoStock 日线 PIT 缓存。"""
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
