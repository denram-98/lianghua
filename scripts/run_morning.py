"""盘前统一编排（薄封装 → quant.features.ops_orchestration.morning）。"""

from __future__ import annotations



import sys

from pathlib import Path



ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))



from quant.features.ops_orchestration import run_morning_orchestration





def main() -> int:

    return run_morning_orchestration(use_inprocess_daily=True)





if __name__ == "__main__":

    raise SystemExit(main())

