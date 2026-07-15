"""盘前日常编排：数据预检 + 当日目标权重。



运行：python "final work/pipeline/run_daily.py"

（实现已迁至 quant.features.ops_orchestration.daily）

"""

from __future__ import annotations



import sys

from pathlib import Path



FW_ROOT = Path(__file__).resolve().parents[1]

REPO_ROOT = FW_ROOT.parent

if str(REPO_ROOT) not in sys.path:

    sys.path.insert(0, str(REPO_ROOT))



from quant.features.ops_orchestration import run_daily_prep





def main() -> None:

    raise SystemExit(run_daily_prep())





if __name__ == "__main__":

    main()

