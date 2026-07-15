"""钉钉/企微 Webhook 测试与 monitor 快照重发。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quant.common.config import load_ops_config, resolve_repo_path
from quant.ops.alerts import (
    build_monitor_webhook_body,
    get_webhook_url,
    send_webhook_detail,
)


def _latest_snapshot(day: str | None = None) -> Path | None:
    ops = load_ops_config()
    paths = ops.get("paths", {})
    root = resolve_repo_path(paths.get("monitor_reports", "final work/reports/monitor"))
    day = day or datetime.now().strftime("%Y-%m-%d")
    monitor_dir = root / day
    if not monitor_dir.is_dir():
        return None
    snaps = sorted(monitor_dir.glob("*.json"))
    return snaps[-1] if snaps else None


def main() -> int:
    parser = argparse.ArgumentParser(description="测试 Webhook 或重发 monitor 告警")
    parser.add_argument(
        "--snapshot",
        default=None,
        help="monitor 快照 JSON；默认取当日最新一份",
    )
    parser.add_argument(
        "--day",
        default=None,
        help="配合默认快照：指定日期 YYYY-MM-DD",
    )
    parser.add_argument(
        "--simple",
        action="store_true",
        help="只发一条简单测试消息，不读快照",
    )
    args = parser.parse_args()

    ops = load_ops_config()
    alerts_cfg = ops.get("alerts", {})
    fmt = alerts_cfg.get("webhook_format", "dingtalk")
    env_name = alerts_cfg.get("webhook_url_env", "ALERT_WEBHOOK_URL")
    url = get_webhook_url(env_name)
    if not url:
        print(f"未设置 {env_name}，请先执行：")
        print(f'  $env:{env_name}="https://oapi.dingtalk.com/robot/send?access_token=..."')
        print("若机器人启用了加签，还需：")
        print('  $env:DINGTALK_SECRET="SEC..."')
        return 1

    if args.simple:
        body = build_monitor_webhook_body(
            alerts=["测试告警｜Webhook 连通性检查"],
            nav=1.0,
            intraday_drawdown=0.0,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            title="量化告警(测试)",
        )
    else:
        snap_path = Path(args.snapshot) if args.snapshot else _latest_snapshot(args.day)
        if snap_path is None or not snap_path.is_file():
            print("找不到 monitor 快照，请指定 --snapshot 或先跑 monitor --force")
            return 1
        data = json.loads(snap_path.read_text(encoding="utf-8"))
        alerts = list(data.get("alerts") or [])
        if not alerts:
            alerts = ["(无业务告警，仅为重发测试)"]
        body = build_monitor_webhook_body(
            alerts=alerts,
            nav=float(data.get("nav", 0)),
            intraday_drawdown=float(data.get("intraday_drawdown", 0)),
            timestamp=str(data.get("timestamp", "")) + " [重发测试]",
            title="量化盘中告警(重发测试)",
        )
        print(f"快照: {snap_path}")

    wh = send_webhook_detail(url, "量化盘中告警(测试)", body, fmt=fmt)
    print(json.dumps(wh, ensure_ascii=False, indent=2))
    if wh["ok"]:
        print("钉钉发送成功，请在群里查看消息。")
        return 0
    print("钉钉发送失败，请根据 errcode/errmsg 排查。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
