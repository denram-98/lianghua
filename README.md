# A 股量化研究与仿真运维系统

本项目把同一套日线选股策略用于两类相互隔离的工作：

- `research/`：因子研究、日线/日内回测和全历史仿真审计。
- `final work/` + `scripts/`：日常拉数、盘前决策、开盘仿真成交、盘中监控和盘后复盘。

项目产出目标持仓和仿真账户状态，但**不包含券商下单、真实资金或真实持仓接口**。

## 第一次使用：先跑通最小流程

下面的命令适用于 Windows PowerShell。第一次使用只需要完成安装和自检，暂时不用修改策略，也不用连接真实账户。

```powershell
# 1. 进入项目目录
cd "E:\aaalianghua"

# 2. 创建并启用虚拟环境（已经有 .venv 时，只运行第二行）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. 安装依赖
python -m pip install -r requirements.txt

# 4. 确认启动器可用
python start.py --list

# 5. 运行测试；这一步通常不需要联网
python -m pytest -q
```

如果 PowerShell 不允许启用虚拟环境，先在当前窗口运行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
```

以后每次重新打开 PowerShell，只需进入项目目录、启用虚拟环境，然后运行 `python start.py`。不带参数时会显示交互菜单；初学者也可以直接输入菜单编号，但脚本或笔记中建议使用不会随菜单顺序变化的 key，例如：

```powershell
python start.py --run morning
```

## 选择你的使用方式

本项目主要有两条互相隔离的使用路径。第一次不要把两套数据目录混在一起。

| 你想做什么 | 使用入口 | 数据目录 | 结果目录 |
|---|---|---|---|
| 学习因子、回测策略 | `research`、`backtest`、`paper_full` | `data/prices_baostock/` | `research/reports/` |
| 每日生成选股结果并模拟调仓 | `morning`、`open_execute`、`monitor`、`eod` | `data/prices/` | `final work/reports/` |

建议先运行 `python start.py --list` 熟悉入口。若只想体验日常仿真，按以下顺序操作：

```powershell
# 首次或需要更新数据时
python start.py --run fetch

# 生成当天目标持仓，但不会成交
python start.py --run morning

# 在交易日开盘后，根据开盘行情执行仿真成交
python start.py --run open_execute

# 盘后生成复盘
python start.py --run eod
```

`open_execute` 只更新项目里的仿真账户，不会向券商发送订单。研究模式需要更严格的数据证据，准备步骤较多，请按照下文“推荐流程”执行。

## 当前架构

```mermaid
flowchart LR
    S["config/strategy.yaml\n共享日线策略"] --> R["research\n研究与回测"]
    S --> O["日常运维"]
    RD["data/prices_baostock\n可信日线 PIT + 旧日内缓存"] --> R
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
| 调仓方式 | `hold_review`（有状态历史回放） | `hold_review`（实际持仓状态） |
| 报告 | `research/reports/` | `final work/reports/` |

两侧共享 `quant/` 核心包和 [`config/strategy.yaml`](config/strategy.yaml)。日线策略的因子权重、持仓数和调仓频率只在这个文件中修改；两个 `experiment.yaml` 只定义各自的数据适配和运行方式。

## 可信研究体系

正式研究不是“跑出收益曲线就算完成”，而是按证据链逐层放行：

1. **数据门禁**：权威股票池、交易日、来源血缘和财务 PIT 不完整时停止，禁止静默缩小样本。
2. **因子准入**：Alpha Zoo 中的正式因子必须绑定假设，并通过固定 OOS、随机对照和 Walk-Forward 的 Alpha Bench。
3. **解释与去重**：记录因子暴露、重复关系和衰减状态，不自动修改正式策略。
4. **执行审计**：回测和全历史仿真生成 Rebalance Notes、Risk X-Ray、策略衰减与理论目标—可成交目标—实际组合偏差。
5. **可复现证据**：每次正式运行生成 Run Card，冻结数据/配置/Git/环境/随机种子与产物哈希。

所有正式入口均采用 **fail-closed**。coverage、PIT、因子准入、风险或组合偏差任一不满足，命令会在写出诊断证据后返回失败；这通常是可信门禁正常工作，不等于程序故障。优先检查：

```text
research/reports/data_quality/latest_coverage.json
research/reports/**/latest_run_card.json
research/reports/**/run_cards/<run_id>/run_card.json
research/reports/**/run_cards/<run_id>/artifacts/
```

当前研究配置要求由独立证据文件绑定的 `date+code` 历史成分股矩阵；缺少该矩阵、收据或缓存哈希绑定时，Alpha Bench 会按设计阻止正式放行。行业元数据目前仍是 `legacy`，因此正式策略的行业暴露与 Risk X-Ray 仍不能形成可信历史结论。外部纯量价候选只做因子间去重，不会把静态行业标签冒充 PIT 行业证据。

## 安装与环境变量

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

`TUSHARE_TOKEN` 不是启动菜单和运行测试的必需项。拉取日常行情时，程序会优先使用 Tushare，并按配置尝试 BaoStock、AkShare 或 efinance；没有 Token 时可使用备用源，但数据完整性和稳定性可能不同。PowerShell 中用 `$env:...` 设置的变量只对当前窗口有效。

## 推荐流程

### 1. 安装后先验证

这一步不访问行情源，用于确认环境和可信研究模块可用：

```powershell
python -m pytest -q
python start.py --list
python research/start.py --list
```

### 2. 准备正式研究数据

研究行情、日常行情和共享财务快照是三个不同产物。建议按以下顺序准备：

```powershell
# 先逐交易日获取历史成分并生成哈希收据（可断点续跑）
python start.py --run fetch_membership

# 再重建独立 PIT 研究行情与权威 coverage 清单
python start.py --run fetch_research -- --force

# 日常缓存是财务补全命令的载体
python start.py --run fetch
python start.py --run check_health

# 为日常与研究标的构建共享 PIT 财务快照
python start.py --run enrich_financials -- --force
```

`fetch_research` 只在历史成分证据完整、日期吻合且收据哈希有效时启动，并写入新的 `prices_pit.parquet`，不会覆盖旧 `prices.parquet`。正式策略的行业暴露与风险审计还需另行补齐 date×code PIT 行业数据；不能通过关闭完整性检查进入正式准入。

### 3. 逐步执行并审查证据

首次使用建议逐步运行，便于定位门禁：

```powershell
python start.py --run research
python start.py --run backtest
python start.py --run paper_full
```

数据和证据准备完成后，可以一键执行：

```powershell
# fetch_research → research → backtest → paper_full
python start.py --pipeline

# 独立的 5 分钟日内回测，不包含在严格日线 pipeline 中
python start.py --run intraday
```

流水线任一步失败即停止。排查顺序是 `latest_coverage.json` → 对应阶段的 `latest_run_card.json` → Run Card 冻结的 JSON/CSV/Markdown 产物。不要只看控制台最后一行，也不要通过放宽风险限制或删除缺失标的让流程“变绿”。

也可使用 `python research/start.py --list` 操作研究子项目。完整门禁、产物和验收规则见 [`research/README.md`](research/README.md)。

### 4. 日常仿真运维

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
python start.py --pipeline      # 严格可信研究流水线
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
| 可信研究 | `fetch_research` | 构建 BaoStock 日线 PIT 历史与 coverage 清单 |
| 可信研究 | `research` | Alpha Bench、Zoo/假设、暴露与因子衰减 |
| 候选研究 | `candidate_source_review` / `candidate_factor_review` / `candidate_source` / `candidate_factor_review_finalize` / `candidate_discover` / `candidate_import` | 生成未批准来源/因子审查包、固定来源、人工签字后生成发现清单，并显式导入不可计算候选；不执行上游代码 |
| 候选研究 | `candidate_data_audit` | 只读核对来源、coverage 清单与实际缓存 SHA-256 |
| 候选研究 | `candidate_provenance_audit` / `candidate_formula_verify` / `candidate_adapter_benchmark` | 核对固定来源、冻结公式期望值，并在真实 PIT 数据上评估已绑定或拟绑定适配器 |
| 候选研究 | `candidate_activation_ready` / `candidate_activation_decide` / `candidate_activate` | 技术 readiness、独立人工决定、显式激活；默认均不修改目录 |
| 候选研究 | `candidate_validate` / `candidate_screen` | 本地适配校验与无收益标签预筛 |
| 候选研究 | `candidate_bench` | 隔离执行 Alpha Bench、重复性和衰退审查 |
| 候选研究 | `candidate_lifecycle` | 用冻结 Bench 证据对账生命周期，最高到 admission_evaluated |
| 候选研究 | `candidate_promote` | 复核冻结证据并记录人工决策；不修改正式策略 |
| 可信研究 | `backtest` | hold_review 回放、调仓/风险/策略衰减/组合偏差审计 |
| 研究分支 | `intraday` | 独立 5 分钟日内回测，不进入严格日线流水线 |
| 可信研究 | `paper_full` | 全历史仿真及 Run Card、风险与组合偏差审计 |
| 工具 | `realtime` / `token` | 实时快照、Token 检查 |
| 工具 | `check_health` / `enrich_financials` | 检查日常缓存、构建共享 PIT 财务快照；不替代研究 coverage 门禁 |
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
| [`research/config/data.yaml`](research/config/data.yaml) | 正式因子研究用 BaoStock 日线 PIT 历史拉取 |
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

日常拉数读取 `config/data.yaml`，按配置使用 Tushare、BaoStock、AkShare、efinance 等数据源，写入 `data/prices/`。正式因子研究拉数读取 `research/config/data.yaml`，使用 BaoStock 日线并写入独立的 `prices_pit.parquet`；旧 `prices.parquet` 保留给本地 Adapter 校验和独立 5 分钟日内回测。不同证据等级的缓存不要混用。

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
| `research/reports/research/` | Alpha Bench、Zoo/假设、暴露、因子衰减与描述性研究报告 |
| `research/reports/backtest/` | 日线/日内回测，以及调仓、风险、策略衰减和组合偏差证据 |
| `research/reports/paper/journal.csv` | 全历史仿真运行索引；快照与正式证据由对应 Run Card 冻结 |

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

- [`docs/external_candidate_factors.md`](docs/external_candidate_factors.md)：外部来源、固定 commit、本地适配、测试、筛选、准入与人工晋升边界。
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
