# 06 日常运营 Runbook

## 1. 时间表（Windows 任务计划）

| 时段 | 脚本 | 职责 |
| --- | --- | --- |
| 盘前 07:30 | `scripts/fetch_market_data.py` | 拉取日线缓存 |
| 盘前 08:30 | `scripts/run_morning.py` | 拉数 + 数据预检 + 目标权重 |
| 开盘 09:31 | `scripts/run_open_execute.py` | 按当日开盘价仿真调仓 |
| 盘中 09:25–15:05 | `scripts/monitor.py --loop` | 持仓监控、快照、Webhook 告警 |
| 盘后 16:05 | `scripts/eod_review.py` | 复盘、生成 `eod_summary.md` |
| 每周（可选） | `pipeline/run_paper.py` | 全量回测审计 |

注册任务：`scripts/ops/register_windows_tasks.ps1`（详见 `scripts/ops/README.md`）。

## 2. 环境变量

| 变量 | 用途 |
| --- | --- |
| `TUSHARE_TOKEN` | 日线/元数据拉取 |
| `ALERT_WEBHOOK_URL` | 盘中 P0/P1 告警（可选） |

## 3. 盘前流程（run_morning）

```bash
python scripts/run_morning.py
```

步骤：

1. 非交易日 → 写日志并退出 0
2. `fetch_market_data.py`
3. `pipeline/run_daily.py` → `reports/daily/YYYY-MM-DD/target_weights.csv`（date 列为决策日）
4. `scripts/run_open_execute.py`（09:31 任务）→ `portfolio_state.json`、`actual_trades.csv`
5. `reports/ops/last_run.json` + `logs/trading/YYYY-MM-DD.log`

## 4. 运维配置

[`config/ops.yaml`](../config/ops.yaml)：监控间隔、日内回撤阈值、Webhook 格式、路径。

## 5. Go-Live 检查清单

```
[ ] 仿真盘 ≥ 8 周无重大故障（run_paper 周频审计）
[ ] 连续 3 日 last_run.json 全步骤 ok=true
[ ] 数据源生产环境延迟 < 5 分钟
[ ] 告警通道已测试（monitor 故意触发）
[ ] 应急清仓流程已书面化（emergency_stop.py）
[ ] 资金 = 心理可承受全部损失
```

## 6. 告警 SLA

| 级别 | 示例 | 响应时间 |
| --- | --- | --- |
| P0 | 数据未更新、风控失效 | 15 分钟 |
| P1 | 信号未生成、行情过期 | 30 分钟 |
| P2 | 绩效偏离预期 | 当日盘后 |

## 7. 铁律

- **禁止**无书面流程的手动覆盖策略
- **禁止**跳过仿真直接实盘

## 8. 验收

- [ ] 手动 `run_morning.py` 产出 `target_weights.csv` 与 `portfolio_state.json`
- [ ] `monitor.py --loop --interval 30` 写入 `reports/monitor/YYYY-MM-DD/*.json`
- [ ] 非交易日任务日志含 `SKIP 非交易日`
- [ ] 删 parquet 后预检失败、exit 1
