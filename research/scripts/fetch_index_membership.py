"""逐交易日抓取指数历史成分，断点续跑并生成 PIT 证据收据。"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
import time

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quant.common.config import get_repo_root
from quant.data.baostock_membership import (
    baostock_membership_endpoint,
    close_baostock_membership_session,
    query_baostock_membership,
)
from quant.data.calendar import latest_trading_day, trading_days_between
from quant.data.membership import (
    MEMBERSHIP_COLUMNS,
    atomic_write_membership_panel,
    membership_receipt_path,
    normalize_membership_panel,
    write_membership_evidence,
)

LOGGER = logging.getLogger(__name__)


def _arguments() -> argparse.Namespace:
    root = get_repo_root()
    parser = argparse.ArgumentParser(
        description="逐交易日构建中证指数 point-in-time 成分证据",
    )
    parser.add_argument("--universe", default="csi500")
    parser.add_argument("--provider", default="baostock", choices=("baostock",))
    parser.add_argument("--start", default="2020-01-01")
    parser.add_argument("--end")
    parser.add_argument(
        "--output",
        type=Path,
        default=root / "data" / "prices_baostock" / "csi500_membership.parquet",
    )
    parser.add_argument("--checkpoint-every", type=int, default=5)
    parser.add_argument("--sleep-seconds", type=float, default=0.05)
    parser.add_argument("--min-members", type=int, default=400)
    parser.add_argument("--max-members", type=int, default=600)
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    end = latest_trading_day(args.end or pd.Timestamp.today()).strftime(
        "%Y-%m-%d"
    )
    sessions = pd.DatetimeIndex(
        pd.to_datetime(trading_days_between(args.start, end))
    ).normalize()
    if sessions.empty:
        raise ValueError("历史成分请求没有交易日")

    if args.output.is_file():
        panel = normalize_membership_panel(
            pd.read_parquet(args.output),
            provider=args.provider,
            min_members_per_session=args.min_members,
            max_members_per_session=args.max_members,
        )
        extra = pd.DatetimeIndex(panel["date"].unique()).difference(sessions)
        if len(extra):
            raise ValueError(
                "已有 membership checkpoint 包含请求区间外日期"
            )
    else:
        panel = pd.DataFrame(columns=MEMBERSHIP_COLUMNS)
    completed = set(pd.to_datetime(panel["date"]).dt.normalize())
    missing = [session for session in sessions if session not in completed]
    LOGGER.info(
        "PIT 成分进度: 已有 %d/%d 个交易日，待抓 %d",
        len(completed),
        len(sessions),
        len(missing),
    )

    try:
        for index, session in enumerate(missing, 1):
            date = session.strftime("%Y-%m-%d")
            codes = query_baostock_membership(
                date,
                universe=args.universe,
            )
            if not args.min_members <= len(codes) <= args.max_members:
                raise ValueError(f"{date} 成分数异常: {len(codes)}")
            addition = pd.DataFrame(
                {
                    "date": session,
                    "code": codes,
                    "membership_source": args.provider,
                }
            )
            panel = pd.concat([panel, addition], ignore_index=True)
            panel = normalize_membership_panel(
                panel,
                provider=args.provider,
                min_members_per_session=args.min_members,
                max_members_per_session=args.max_members,
            )
            if (
                index % max(1, args.checkpoint_every) == 0
                or index == len(missing)
            ):
                atomic_write_membership_panel(args.output, panel)
                LOGGER.info(
                    "checkpoint: %s，%d/%d 个交易日",
                    date,
                    len(completed) + index,
                    len(sessions),
                )
            if args.sleep_seconds > 0:
                time.sleep(args.sleep_seconds)
    finally:
        close_baostock_membership_session()

    panel_path, receipt_path = write_membership_evidence(
        args.output,
        panel=panel,
        universe=args.universe,
        provider=args.provider,
        endpoint=baostock_membership_endpoint(args.universe),
        expected_sessions=sessions,
        min_members_per_session=args.min_members,
        max_members_per_session=args.max_members,
        receipt_path=membership_receipt_path(args.output),
    )
    print(f"PIT 成分 panel: {panel_path}")
    print(f"PIT 成分 receipt: {receipt_path}")
    print(
        f"交易日={len(sessions)}，历史成分并集={panel['code'].nunique()}"
    )


if __name__ == "__main__":
    main()
