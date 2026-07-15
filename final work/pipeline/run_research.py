"""兼容入口 → research/pipeline/run_research.py"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parents[2] / "research" / "pipeline" / "run_research.py"

if __name__ == "__main__":
    raise SystemExit(subprocess.call([sys.executable, str(_TARGET), *sys.argv[1:]]))
