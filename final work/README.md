# 日常仿真运维

`final work/` 保存日常运行配置、兼容入口和运维报告；实际 CLI 主要位于根目录 `scripts/`。历史研究与回测位于 [`research/`](../research/README.md)，不要混用两侧的数据、配置或报告路径。

本流程只维护仿真账户，不包含券商实盘接口。

## 配置边界

| 文件 | 职责 |
|---|---|
| `../config/strategy.yaml` | 研究与日常唯一共享的日线策略规格 |
| `../config/data.yaml` | 日常行情、财务、实时与开盘行情源 |
| `config/experiment.yaml` | 日常数据 Adapter、`hold_review` 和预检参数 |
| `config/ops.yaml` | 调度、监控、告警、盘中调整、路径和仿真初始值 |
| `config/universe.yaml` | 日常可交易股票池过滤 |
| `config/costs.yaml` | 日常仿真成本 |
| `config/risk_limits.yaml` | 日常组合限额 |

因子权重、持仓数和日线策略调仓频率不要写入 `experiment.yaml`，统一修改根目录 `config/strategy.yaml`。

## 标准交易日流程

```mermaid
flowchart LR
    F["07:30 fetch"] --> M["08:30 morning\n生成目标权重"]
    M --> X["09:31 open_execute\n仿真成交"]
    X --> MON["盘中 monitor / intraday_adjust"]
    MON --> E["16:05 eod"]
```

### 07:30 更新日线

```powershell
python scripts/fetch_market_data.py --morning
# 或
python start.py --run fetch -- --morning
```

日常缓存写入 `data/prices/prices.parquet`。

### 08:30 盘前决策

```powershell
python scripts/run_morning.py
# 或
python start.py --run morning
```

实际步骤：交易日检查 → 增量拉数 → 数据预检 → 构建股票池 → 生成当日 `target_weights.csv` → 更新 `last_run.json`。

`run_morning.py` **不修改仿真持仓，也不写仿真成交**。

只想调试目标权重、不重新拉数时：

```powershell
python "final work/pipeline/run_daily.py"
# 或
python start.py --run daily
```

### 09:31 开盘仿真成交

```powershell
python scripts/run_open_execute.py
# 或
python start.py --run open_execute
```

该阶段会校验当日目标权重、补充并确认当日开盘行情、更新 `portfolio_state.json`，并按成交日期写入 `actual_trades.csv`。`paper_apply_daily.py` 是其底层单步入口，通常不需要手工运行。

### 盘中监控

```powershell
# 单次检查
python scripts/monitor.py

# 循环至 ops.yaml 的 session_end
python scripts/monitor.py --loop

# 请求停止循环监控
python scripts/monitor.py --stop
```

监控实时价、行情新鲜度、相对开盘回撤、目标权重偏离和 Webhook 告警。配置位于 `config/ops.yaml` 的 `monitor` 与 `alerts` 段。

### 盘中分钟级调整

```powershell
# 默认只生成建议，不改仿真状态
python scripts/run_intraday_adjust.py

# 显式应用到仿真账户
python scripts/run_intraday_adjust.py --apply

# 按配置间隔循环并应用
python scripts/run_intraday_adjust.py --loop --apply
```

流程读取当日 `target_weights.csv` 和当前仿真持仓，按实时价相对今开涨跌对权重做轻量覆盖，写入：

```text
reports/daily/YYYY-MM-DD/intraday_target_weights_HHMMSS.csv
```

只有传 `--apply` 或将 `ops.yaml` 的 `intraday_adjust.execution.apply_to_paper` 设为 `true` 才更新仿真账户。这套日常调整不读取 `research/config/experiment_intraday.yaml`。

### 16:05 盘后复盘

```powershell
python scripts/eod_review.py
# 或
python start.py --run eod
```

复盘会读取当日目标权重、仿真成交和账户状态，生成 `eod_summary.md`。

## 报告与状态

| 路径 | 说明 |
|---|---|
| `reports/daily/YYYY-MM-DD/target_weights.csv` | 盘前目标权重与决策证据 |
| `reports/daily/YYYY-MM-DD/actual_trades.csv` | 开盘或盘中应用后的仿真成交 |
| `reports/daily/YYYY-MM-DD/intraday_target_weights_HHMMSS.csv` | 盘中调整建议 |
| `reports/daily/YYYY-MM-DD/eod_summary.md` | 盘后摘要 |
| `reports/paper/portfolio_state.json` | 仿真持仓、现金和 NAV |
| `reports/paper/nav_history.csv` | 仿真净值历史 |
| `reports/monitor/YYYY-MM-DD/` | 监控快照 |
| `reports/ops/last_run.json` | 最近一次盘前/开盘阶段的运行清单 |
| `../logs/trading/YYYY-MM-DD.log` | 盘前编排日志 |

运行日期、目标权重目录日期和文件内日期必须一致，否则开盘执行应拒绝成交。不要手工拼接或复制旧日 `target_weights.csv` 冒充当日输入。

## Windows 自动任务

```powershell
.\scripts\ops\register_windows_tasks.ps1
```

脚本创建 `QuantFetch`、`QuantMorning`、`QuantMonitor`、`QuantOpenExecute` 和 `QuantEod` 五个工作日任务。详见 [`../scripts/ops/README.md`](../scripts/ops/README.md)。

## 研究入口

因子 IC、BaoStock 全量历史、日线/日内回测和全历史仿真审计请使用 `research/`。`pipeline/run_research.py`、`run_backtest.py` 和 `run_paper.py` 仅保留为旧命令转发入口。
