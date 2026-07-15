# 回测研究子项目

与 **日常选股/仿真运维**（`final work/` + `scripts/`）分离，专用于：

- 历史数据拉取（BaoStock 5 分钟 → 聚合日线）
- 因子研究（IC / 分组收益）
- 历史回测与仿真审计

共享底层 `quant` 包，配置与报告输出在本目录独立维护。

## 目录

```
research/
├── config/          # 实验、拉数、成本、风控（与 ops 分离）
├── pipeline/        # run_research / run_backtest / run_paper
├── scripts/         # fetch_historical.py
├── reports/         # 研究/回测产出（gitignore 大文件）
└── start.py         # 本子项目启动器
```

## 快速开始

```powershell
# 1. 拉取历史 5 分钟线（调试可加 --max-stocks 5 --force）
python research/scripts/fetch_historical.py --force

# 2. 因子研究
python research/pipeline/run_research.py

# 3. 历史回测（日线，5 分钟缓存自动聚合）
python research/pipeline/run_backtest.py

# 4. 日内回测（直接用 5 分钟 bar，不聚合）
python research/pipeline/run_intraday_backtest.py

# 5. 仿真审计（周频）
python research/pipeline/run_paper.py
```

或使用本子项目菜单：

```powershell
python research/start.py
```

## 数据

| 用途 | 路径 | 说明 |
|------|------|------|
| 5 分钟缓存 | `data/prices_baostock/prices.parquet` | 拉数写入 |
| 读入配置 | `research/config/experiment.yaml` | `aggregate_intraday_to_daily: true` |

**拉数逻辑（默认）**：对比 `csi500` 股票池，缓存里缺哪只拉哪只；500 只齐全则跳过网络请求。  
**checkpoint**：每拉完一只立即写盘，中断后重跑会从已有缓存续拉。  
**`--force`**：忽略缓存，全量重拉整个股票池。

日常运维使用 `data/prices/`（Tushare/AkShare 增量日线），**不要与回测缓存混用**。

## 与日常运维的边界

| | research（本目录） | ops（final work + scripts） |
|--|-------------------|---------------------------|
| 配置 | `research/config/experiment.yaml` | `final work/config/experiment.yaml` |
| 调仓模式 | `rebalance_mode: full` | `hold_review` |
| 数据源 | BaoStock 全量 5min | Tushare/AkShare 增量日线 |
| 报告 | `research/reports/` | `final work/reports/daily|paper|monitor` |

策略参数试验在 research 完成；上线前将因子权重等同步到 `final work/config/experiment.yaml`。

## 日内策略（5 分钟 bar）

与日线回测分离，使用独立配置 **`research/config/experiment_intraday.yaml`**：

| | 日线回测 | 日内回测 |
|--|---------|---------|
| 配置 | `experiment.yaml` | `experiment_intraday.yaml` |
| 数据 | 5min → 聚合日线 | 原始 5min bar |
| 引擎 | `BacktestEngine` | `IntradayBacktestEngine` |
| 命令 | `run_backtest.py` | `run_intraday_backtest.py` |

```powershell
python research/pipeline/run_intraday_backtest.py
# 或
python research/start.py --run intraday
```

默认策略 `intraday_momentum`：过去 12 根 bar 动量，每 12 根 bar 调仓，**收盘清仓**（不隔夜）。

改参数：编辑 `experiment_intraday.yaml` 的 `strategy:` / `intraday:` 段。  
新策略：在 `quant/strategies/` 实现类，并在 `research/intraday/strategy_factory.py` 注册。

**日常运维不受影响**（仍用 `final work` + 日线 + `hold_review`）。

## 兼容入口

旧命令仍可用（转发至本目录）：

```powershell
python "final work/pipeline/run_backtest.py"
```
