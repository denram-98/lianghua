# A 股量化研究与仿真运维系统

本项目把同一套日线选股策略用于两类相互隔离的工作：

- `research/`：因子研究、日线/日内回测和全历史仿真审计。
- `final work/` + `scripts/`：日常拉数、盘前决策、开盘仿真成交、盘中监控和盘后复盘。

项目产出目标持仓和仿真账户状态，但**不包含券商下单、真实资金或真实持仓接口**。

## 当前架构

```mermaid
flowchart LR
    S["config/strategy.yaml\n共享日线策略"] --> R["research\n研究与回测"]
    S --> O["日常运维"]
    RD["data/prices_baostock\nBaoStock 5 分钟缓存"] --> R
    OD["data/prices\n日常增量日线"] --> O
    R --> RR["research/reports"]
    O --> TW["08:30 目标权重"]
    TW --> EX["09:31 open_execute"]
    EX --> PS["仿真账户状态"]
    PS --> MON["监控 / 调整 / 复盘"]
```

| | 回测研究 | 日常运维 |
|---|---|---|
| 目录 | `research/` | `final work/` + `scripts/` |
| 数据 | `data/prices_baostock/` | `data/prices/` |
| 运行配置 | `research/config/experiment.yaml` | `final work/config/experiment.yaml` |
| 调仓方式 | `full` | `hold_review` |
| 报告 | `research/reports/` | `final work/reports/` |

两侧共享 `quant/` 核心包和 [`config/strategy.yaml`](config/strategy.yaml)。日线策略的因子权重、持仓数和调仓频率只在这个文件中修改；两个 `experiment.yaml` 只定义各自的数据适配和运行方式。

## 安装

需要 Python 3.10 或更高版本：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python start.py --list
```

按需设置环境变量：

```powershell
$env:TUSHARE_TOKEN="你的 token"
$env:ALERT_WEBHOOK_URL="https://..."
$env:DINGTALK_SECRET="SEC..."  # 仅钉钉加签机器人需要
```

`.env.example` 只提供变量名示例，项目**不会自动加载 `.env`**。请使用 PowerShell/系统环境变量，或自行接入 `python-dotenv`。

## 推荐流程

### 研究与回测

```powershell
# BaoStock 5 分钟历史 → 因子研究 → 日线回测 → 仿真审计
python start.py --pipeline

# 独立的 5 分钟日内回测，不包含在上述 pipeline 中
python start.py --run intraday
```

`--pipeline` 实际执行：

1. `research/scripts/fetch_historical.py`
2. `research/pipeline/run_research.py`
3. `research/pipeline/run_backtest.py`
4. `research/pipeline/run_paper.py`

也可使用 `python research/start.py --list` 操作研究子项目。详见 [`research/README.md`](research/README.md)。

### 日常仿真运维

```powershell
# 08:30：交易日检查、增量拉数、预检、生成目标权重
python start.py --run morning

# 09:31：校验当日目标权重并按开盘行情执行仿真调仓
python start.py --run open_execute

# 盘中循环监控与盘后复盘
python start.py --run monitor_loop
python start.py --run eod
```

重要：`morning` **不会修改仿真持仓**。仿真成交已独立到 `open_execute`。

## 统一启动器

使用 key 比编号稳定；编号可能随菜单调整：

```powershell
python start.py                 # 分组交互菜单
python start.py --list          # 当前入口、路径和提示
python start.py --run KEY       # 执行指定入口
python start.py --pipeline      # 研究流水线
```

当前入口：

| 分组 | key | 作用 |
|---|---|---|
| 日常 | `fetch` | 更新 `data/prices/prices.parquet` |
| 日常 | `morning` | 拉数并生成目标权重，不成交 |
| 日常 | `open_execute` | 按开盘行情更新仿真账户 |
| 日常 | `monitor` / `monitor_loop` / `monitor_stop` | 单次监控、循环监控、请求停止 |
| 日常 | `intraday_adjust` | 生成盘中调整建议，默认不应用 |
| 日常 | `eod` | 盘后复盘 |
| 日常单步 | `daily` | 只生成目标权重，不拉数、不成交 |
| 日常单步 | `paper_daily` | 仿真日更底层入口，通常由 `open_execute` 调用 |
| 研究 | `fetch_research` | 获取研究用 BaoStock 5 分钟历史 |
| 研究 | `research` / `backtest` / `intraday` | 因子研究、日线回测、日内回测 |
| 研究 | `paper_full` | 全历史仿真审计 |
| 工具 | `realtime` / `token` | 实时快照、Token 检查 |
| 工具 | `check_health` / `enrich_financials` | 缓存健康检查、补全财务数据 |
| 工具 | `win_tasks` / `emergency` | 注册任务计划、紧急停盘模板 |

`daily_prep` 和 `checklist` 只保留为兼容入口，默认新流程不应依赖它们。

向子脚本传参时，在 `--run` 后增加 `--`：

```powershell
python start.py --run realtime -- --codes 600519,000001
python start.py --run intraday_adjust -- --apply
```

## Windows 自动任务

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\ops\register_windows_tasks.ps1
```

当前创建 5 个工作日任务：

| 时间 | 任务 | 行为 |
|---|---|---|
| 07:30 | `QuantFetch` | 更新日常日线缓存 |
| 08:30 | `QuantMorning` | 生成目标权重 |
| 09:25 | `QuantMonitor` | 循环监控至收盘 |
| 09:31 | `QuantOpenExecute` | 执行开盘仿真调仓 |
| 16:05 | `QuantEod` | 盘后复盘 |

详见 [`scripts/ops/README.md`](scripts/ops/README.md)。注册后应逐个手动触发，确认 Python 环境、脚本参数和日志正常。

## 配置速查

| 文件 | 当前职责 |
|---|---|
| [`config/strategy.yaml`](config/strategy.yaml) | 两侧唯一共享的日线策略规格 |
| [`config/data.yaml`](config/data.yaml) | 日常行情、财务、实时行情和开盘行情配置 |
| [`research/config/data.yaml`](research/config/data.yaml) | 研究用 BaoStock 5 分钟历史拉取 |
| [`research/config/experiment.yaml`](research/config/experiment.yaml) | 日线研究数据适配、有状态持仓审查和研究参数 |
| [`research/config/experiment_intraday.yaml`](research/config/experiment_intraday.yaml) | 独立日内策略和回测参数 |
| [`final work/config/experiment.yaml`](final%20work/config/experiment.yaml) | 日常数据适配、持有审查和盘前预检 |
| [`final work/config/ops.yaml`](final%20work/config/ops.yaml) | 调度、监控、告警、盘中调整、路径和仿真初始值 |
| `research/config/{universe,costs,risk_limits}.yaml` | 研究侧股票池、成本和风控 |
| `final work/config/{universe,costs,risk_limits}.yaml` | 日常侧股票池、成本和风控 |

配置由 `quant.common.config` 统一加载：

- `load_strategy_config()`：共享策略。
- `load_data_config()`：日常拉数配置。
- `load_experiment(profile="ops" | "research")`：加载对应实验配置并注入共享策略。
- `load_ops_config()`：日常运维配置。

## 数据、策略与交易规则

日常拉数读取 `config/data.yaml`，按配置使用 Tushare、BaoStock、AkShare、efinance 等数据源，写入 `data/prices/`。研究拉数读取 `research/config/data.yaml`，使用 BaoStock 5 分钟数据并写入 `data/prices_baostock/`。两类缓存不要混用。

共享日线策略默认是 `multi_factor`：动量、低波动和财务价值。实现位于 `quant/strategies/`，因子位于 `quant/factors/`，工厂位于 `quant/features/signal_generation/strategy_factory.py`。

`research/config/experiment_intraday.yaml` 的 `intraday_momentum` 是独立日内策略，不读取根目录日线策略规格。

回测和仿真包含 A 股交易约束，具体以 [`quant/backtest/engine.py`](quant/backtest/engine.py)、[`quant/features/paper_trading/`](quant/features/paper_trading/) 和 [`docs/a_share_rules.md`](docs/a_share_rules.md) 为准。

## 日常产出

| 路径 | 说明 |
|---|---|
| `final work/reports/daily/YYYY-MM-DD/target_weights.csv` | 盘前目标权重与选股证据 |
| `final work/reports/daily/YYYY-MM-DD/actual_trades.csv` | 开盘或显式应用调整后的仿真成交 |
| `final work/reports/daily/YYYY-MM-DD/intraday_target_weights_HHMMSS.csv` | 盘中调整建议 |
| `final work/reports/daily/YYYY-MM-DD/eod_summary.md` | 盘后复盘 |
| `final work/reports/paper/portfolio_state.json` | 仿真现金、持仓和 NAV |
| `final work/reports/paper/nav_history.csv` | 仿真净值历史 |
| `final work/reports/monitor/YYYY-MM-DD/` | 盘中风控快照 |
| `final work/reports/ops/last_run.json` | 最近一次运行清单 |
| `logs/trading/YYYY-MM-DD.log` | 盘前编排日志 |
| `research/reports/research/` | IC、分组收益和研究报告 |
| `research/reports/backtest/` | 日线/日内回测结果 |
| `research/reports/paper/` | 全历史仿真审计 journal 和快照 |

## 目录结构

```text
aaalianghua/
├── start.py                 # 分组统一启动器
├── config/                  # 共享策略 + 日常拉数配置
├── quant/                   # 数据、因子、策略、回测、仿真和 features
├── research/                # 独立研究子项目及其报告
├── final work/              # 日常配置、兼容入口和运维报告
├── scripts/                 # 日常 CLI 与 Windows 任务计划
├── data/                    # 日常/研究缓存与财务快照
├── tests/
└── docs/
```

`final work/pipeline/run_research.py`、`run_backtest.py` 和 `run_paper.py` 是旧命令兼容入口，新的研究实现位于 `research/pipeline/`。

## 修改与验证

| 修改内容 | 主要位置 | 建议验证 |
|---|---|---|
| 日线策略、因子权重、持仓数 | `config/strategy.yaml` | `research` → `backtest` |
| 日常行情、财务和实时源 | `config/data.yaml` | `fetch` / `realtime` |
| 研究历史拉取 | `research/config/data.yaml` | `fetch_research` |
| 日线研究运行方式 | `research/config/experiment.yaml` | `research` / `backtest` |
| 日内回测策略 | `research/config/experiment_intraday.yaml` | `intraday` |
| 日常持有审查和预检 | `final work/config/experiment.yaml` | `daily` / `morning` |
| 盘中监控和调整 | `final work/config/ops.yaml` | `monitor` / `intraday_adjust` |
| 仿真成交 | `quant/features/paper_trading/` | 对应测试 + `open_execute` 仿真演练 |

安装依赖后运行测试：

```powershell
python -m pytest -q
```

## 延伸阅读

- [`PROJECT_STRUCTURE.md`](PROJECT_STRUCTURE.md)：研究与运维职责边界。
- [`research/README.md`](research/README.md)：研究子项目。
- [`final work/README.md`](final%20work/README.md)：日常运维。
- [`quant/features/README.md`](quant/features/README.md)：业务能力模块。
- [`scripts/ops/README.md`](scripts/ops/README.md)：Windows 任务计划。
- [`docs/real_data_guide.md`](docs/real_data_guide.md)：真实行情接入。
- [`final work/docs/06_ops_runbook.md`](final%20work/docs/06_ops_runbook.md)：运行与 Go-Live 检查。

## 实盘边界与风险

仓库没有券商 API。`target_weights.csv`、`actual_trades.csv` 和 `portfolio_state.json` 都是研究或仿真产物，不代表真实委托或成交。

接入实盘前应另建券商适配层，并验证幂等下单、成交回报对账、人工复核和紧急停止机制。本项目仅供学习与研究；历史回测和仿真表现不代表未来收益。
