"""[已弃用] 请使用 scripts/run_morning.py 或 final work/pipeline/run_daily.py。"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.features.ops_orchestration import run_daily_prep


def main() -> None:
    warnings.warn(
        "daily_prep.py 已弃用，请改用: python scripts/run_morning.py 或 "
        'python "final work/pipeline/run_daily.py"',
        DeprecationWarning,
        stacklevel=1,
    )
    raise SystemExit(run_daily_prep())


if __name__ == "__main__":
    main()
