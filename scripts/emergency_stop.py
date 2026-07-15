"""紧急停盘脚本（模板）。

实盘前必须接入券商接口并实测。本骨架定义流程，**不**包含真实下单代码。
触发场景：
    - 数据异常严重
    - 系统/接口故障
    - 风控连续触发
    - 操作员手动决策

接入后流程应：
    1. 锁定新开仓
    2. 对当前持仓全部生成市价卖单（盘中）/ 收盘集合竞价卖单（接近收盘）
    3. 告警全渠道发送
    4. 写入紧急事件日志
"""
from __future__ import annotations

import sys
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def lock_new_orders():
    print("[STOP] 锁定新开仓（伪实现）")


def liquidate_all():
    print("[STOP] 清仓所有持仓（伪实现）")
    # TODO: 接入券商接口，遍历持仓发送卖单
    return []


def broadcast_alert(reason: str):
    print(f"[ALERT] 紧急停盘已触发: {reason}")
    # TODO: 邮件 / 钉钉 / 企微 webhook


def main():
    reason = " ".join(sys.argv[1:]) or "manual"
    now = datetime.now()
    print(f"=== 紧急停盘 @ {now} 原因: {reason} ===")

    lock_new_orders()
    orders = liquidate_all()
    broadcast_alert(reason)

    log_dir = ROOT / "logs" / now.strftime("%Y-%m-%d")
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "emergency_stop.log").write_text(
        f"{now.isoformat()} reason={reason} orders={len(orders)}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
