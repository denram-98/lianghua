# A股量化实战系统

> **本文档面向新手**  
> 假设你刚接触量化或刚接手本仓库，需要从零理解：数据从哪来、策略在哪改、如何回测验证、日常如何自动跑、以及怎样安全地走到实盘。  
> 有经验者可跳转：[统一启动器 start.py](#统一启动器-startpy) · [推荐学习路径](#推荐学习路径) · [代码架构](#代码架构quantfeatures) · [改功能速查表](#改功能速查表改什么--改哪里) · [每日自动运行](#每日自动运行windows) · [配置文件速查](#配置文件速查)

---

## 这个项目是做什么的？

一句话：

> **拉取 A 股真实日线 → 策略打分选股 → 回测/仿真验证 A 股交易规则 → 每个交易日输出目标持仓并维护仿真账户；真实下单需自行对接券商。**

| 特点 | 说明 |
|------|------|
| 真实行情 | Tushare / AkShare / efinance 多源降级，可缓存为 parquet |
| 功能聚合 | 业务逻辑集中在 `quant/features/`（数据、信号、组合、仿真、编排） |
| 研究流水线 | `final work/pipeline/`：研究 → 回测 → 质检 → 周频仿真审计 |
| **统一启动** | 根目录 `start.py`：菜单或命令行启动全部入口，无需记路径 |
| **交易日自动化** | `run_morning` 盘前一条龙；`monitor` 盘中风控；`eod_review` 盘后复盘 |
| **不含券商下单** | 产出目标权重 CSV 与仿真持仓状态；实盘委托需自建 |

---

## 你能做什么、不能做什么？

| 能力 | 状态 | 入口 |
|------|------|------|
| **一键启动全部脚本** | ✅ | **`python start.py`**（推荐新手） |
| 拉取/缓存日线、实时快照 | ✅ | `start.py --run fetch` / `realtime` |
| 因子研究与历史回测 | ✅ | `start.py --run research` / `backtest` |
| 数据与成本压测 | ✅ | `start.py --run checklist` |
| 盘前目标持仓权重 | ✅ | `start.py --run morning` 或 `daily` |
| 仿真盘跨日持仓与成交 | ✅ | `start.py --run paper_daily`（逻辑在 `quant/features/paper_trading/`） |
| 盘前/盘中/盘后自动编排 | ✅ | `morning` / `monitor_loop` / `eod` |
| Windows 任务计划无人值守 | ✅ | `start.py --run win_tasks` |
| **券商自动下单、查资金** | ❌ | 需自建 `quant/broker/` 等 |

---

## 推荐学习路径

**先走完研究链路，再开自动化，最后才考虑实盘。** 不要跳过回测与仿真。

```mermaid
flowchart LR
    A[安装依赖] --> B[拉取缓存行情]
    B --> C[因子研究]
    C --> D[历史回测]
    D --> E[质量检查]
    E --> F[周频仿真审计]
    F --> G[盘前 run_morning]
    G --> H[注册自动任务]
    H --> I[接入券商]
```

| 阶段 | 命令 | 产出 |
|------|------|------|
| 0 | `pip install -r requirements.txt` | 环境就绪 |
| 1 | `python start.py --run fetch` | `data/prices/prices.parquet` |
| 2–5 | `python start.py --pipeline` | 研究 → 回测 → 质检 → 仿真（逐步，失败即停） |
| 6 | `python start.py --run morning` | 目标权重 + 仿真状态 + `last_run.json` |
| 7 | `python start.py --run win_tasks` | 工作日定时任务 |
| 8 | 自建券商层 | 真实委托 |

也可在阶段 1–7 使用 `python start.py` 打开菜单，按编号选择（`--list` 查看编号与 key）。

---

## 代码架构：`quant/features`

重构后，**日常业务优先看 `quant/features/`**；`quant/data`、`quant/strategies` 等仍是底层实现。

```mermaid
flowchart TB
    subgraph scripts [scripts 薄封装]
        RM[run_morning.py]
        MON[monitor.py]
        EOD[eod_review.py]
    end
    subgraph features [quant/features]
        DI[data_ingestion<br/>行情/预检/实时]
        SG[signal_generation<br/>策略工厂]
        PC[portfolio_construction<br/>目标权重/成本/风控]
        PT[paper_trading<br/>仿真状态机]
        OC[ops_orchestration<br/>盘前编排]
        RC[risk_control<br/>偏离/限额]
    end
    subgraph legacy [底层模块]
        DATA[quant/data]
        STRAT[quant/strategies]
        BT[quant/backtest]
    end
    RM --> OC
    OC --> DI
    OC --> OC
    OC --> PT
    DI --> DATA
    SG --> STRAT
    PC --> BT
    MON --> DI
    MON --> PT
    MON --> RC
```

| 功能域 | 路径 | 职责 |
|--------|------|------|
| 通用配置 | `quant/common/` | `load_experiment()`、`load_ops_config()`、仓库路径解析 |
| 数据接入 | `quant/features/data_ingestion/` | 读 experiment 配置拉行情、预检、股票池、实时行情工厂 |
| 信号生成 | `quant/features/signal_generation/` | `make_strategy()` 读 `experiment.yaml` 实例化策略 |
| 组合构建 | `quant/features/portfolio_construction/` | 信号 → 目标权重，成本/风控限额 |
| 仿真盘 | `quant/features/paper_trading/` | `portfolio_state.json` 跨日持仓、日更调仓 |
| 风控 | `quant/features/risk_control/` | 权重偏离、限额字典（盘中用） |
| 运维编排 | `quant/features/ops_orchestration/` | `run_daily_prep`、`run_morning_orchestration` |
| 告警 | `quant/ops/` | Webhook、`check_risk()` |

`final work/pipeline/_common.py` 保留**薄封装**，内部转发到 `quant.features`，旧脚本无需大改。

**旧 import / 模块兼容（重构后）**

| 旧写法 | 现推荐 |
|--------|--------|
| `from final work.pipeline._common import load_prices, make_strategy` | 仍可用（转发至 `quant.features`） |
| `from quant.ops.config import load_ops_config` | 仍可用（转发至 `quant.common.config`） |
| `scripts/daily_prep.py` | 已弃用 → `run_morning.py` 或 `run_daily.py` |

配置统一从 `quant.common.config` 读取：`load_data_config()`（`config/data.yaml`）、`load_experiment()` / `load_fw_yaml()`（`final work/config/*.yaml`）、`load_ops_config()`（`ops.yaml`）。

---

## 目录结构（先认路）

```
aaalianghua/
├── start.py                   # 【推荐】统一启动器：菜单 / --run / --pipeline
├── quant/
│   ├── features/              # 【主】按业务聚合的能力模块
│   ├── common/                # 统一配置与路径
│   ├── data/                  # 多源拉取、清洗、交易日历（底层）
│   ├── strategies/            # 策略类实现
│   ├── factors/               # 因子计算
│   ├── backtest/              # 回测引擎
│   ├── paper/                 # 仿真撮合底层（features 调用）
│   └── ops/                   # 告警与盘中检查
├── config/data.yaml           # 拉数专用（fetch_market_data）
├── final work/
│   ├── config/                # experiment / universe / costs / risk / ops
│   ├── pipeline/              # 研究、回测、质检、盘前（薄入口）
│   └── reports/               # daily / paper / monitor / ops / backtest ...
├── scripts/                   # 运维脚本（推荐日常入口）
│   └── ops/                   # Windows 任务计划注册
├── logs/trading/              # 盘前编排日志（运行后生成）
├── data/prices/               # prices.parquet 缓存
└── docs/                      # 数据指南、A 股规则、Runbook
```

**新手改什么：** 见下节 [改功能速查表](#改功能速查表改什么--改哪里)。

---

## 改功能速查表（改什么 → 改哪里）

> 按「你想改的行为」查表；**配置能解决的优先改 yaml**，逻辑才改 Python。  
> 改完后「建议验证」列给出最小命令，避免改完不知道要不要重跑全流程。

### 数据与股票池

| 你想改… | 改这里 | 建议验证 |
|---------|--------|----------|
| 拉哪些股票（沪深300/500/自选） | `config/data.yaml` → `universe` / `codes`；或 `experiment.yaml` → `data.universe` | `python scripts/fetch_market_data.py` |
| 一次拉多少只（防限流） | `config/data.yaml` → `max_stocks`；`experiment.yaml` → `data.max_stocks` | 同上 |
| 历史区间起止 | `config/data.yaml` → `start` / `end`；`experiment.yaml` → `data.start` / `end` | 同上 |
| 数据源优先级（Tushare/AkShare/efinance） | `config/data.yaml` → `sources`；`experiment.yaml` → `data.sources` | 同上 |
| 强制保留 AkShare 备用 | `experiment.yaml` → `data.ensure_akshare_backup` | 同上 |
| ST/停复牌/复权元数据（Tushare） | `experiment.yaml` → `data.metadata.*` | 拉数后看 parquet 中 `is_st` / `is_suspended` |
| 请求节流、熔断、补字段 | `config/data.yaml` → `fetcher`；`experiment.yaml` → `data.fetcher` | 拉数日志是否频繁切换源 |
| 缓存目录与文件名 | `config/data.yaml` → `output`；`experiment.yaml` → `cache_dir` / `cache_file` | 确认 `data/prices/prices.parquet` 更新 |
| 回测/盘前读缓存还是在线拉 | `experiment.yaml` → `data.loader`：`csv` / `real` | `python scripts/run_morning.py` |
| 可交易池：剔除 ST、停牌、流动性 | `final work/config/universe.yaml` | `run_backtest.py` 或 `run_daily.py` |
| 数据清洗（复权、异常值） | `quant/data/cleaner.py` | `checklist.py` |
| 数据预检：滞后天数、缺失率 | `quant/features/data_ingestion/precheck.py`；关闭滞后检查 → `experiment.yaml` → `daily.skip_staleness_check` | `run_morning.py`（故意坏数据应 exit 1） |
| 实时行情源与缓存 TTL | `config/data.yaml` → `realtime` | `fetch_realtime_quotes.py` |
| 底层某数据源实现 | `quant/data/fetchers/tushare_source.py` 等 | 单源拉数测试 |

### 因子、策略与组合

| 你想改… | 改这里 | 建议验证 |
|---------|--------|----------|
| 切换多因子 / 动量策略 | `experiment.yaml` → `strategy.name` | `run_backtest.py` |
| 持仓只数 | `experiment.yaml` → `strategy.n_holdings` | 同上 |
| 多因子权重（动量/低波/价值） | `experiment.yaml` → `strategy.factor_weights` | `run_research.py` → `run_backtest.py` |
| 策略逻辑（因子组合、调仓频率） | `quant/strategies/multi_factor.py` 等 | `run_research.py` → `run_backtest.py` |
| 新增一种策略 | 新建 `quant/strategies/*.py` + 改 `quant/features/signal_generation/strategy_factory.py` | 同上 |
| 单个因子公式 | `quant/factors/*.py` | `run_research.py` |
| 行业中性 / 截面 z-score | `quant/factors/neutralize.py` 等 | `run_research.py` |
| Top N → 等权 → 目标权重 | `quant/features/portfolio_construction/weight_builder.py` | `run_daily.py` 看 `target_weights.csv` |
| 单票 / 行业权重上限 | `final work/config/risk_limits.yaml` | `run_backtest.py`；盘前 CSV 权重和 |
| 佣金、印花税、滑点 | `final work/config/costs.yaml` | `run_backtest.py`；`checklist.py` 成本压测 |
| 成本压测倍数 | `costs.yaml` → `stress_multiplier`；`checklist.py` 调用方式 | `checklist.py` |

### 回测、研究与仿真

| 你想改… | 改这里 | 建议验证 |
|---------|--------|----------|
| 回测初始资金（归一化） | `experiment.yaml` → `backtest.initial_cash` | `run_backtest.py` |
| T+1、涨跌停、成交价格假设 | `quant/backtest/engine.py` | `run_backtest.py`；对照 `docs/a_share_rules.md` |
| 流动性参与率、冲击成本（单笔） | `quant/execution/simulator.py` | 进阶；默认回测以引擎为主 |
| IC / 分组收益参数 | `experiment.yaml` → `research.n_quantiles` / `forward_days` | `run_research.py` |
| 周频全量仿真审计 | `final work/pipeline/run_paper.py` | 每周跑一次 |
| Go-Live 最少仿真周数 | `experiment.yaml` → `paper.min_weeks` | 看 `reports/paper/journal.csv` |
| 仿真初始 NAV、状态文件路径 | `final work/config/ops.yaml` → `paper` / `paths.paper_state` | `run_morning.py` 后看 `portfolio_state.json` |
| 仿真日更调仓逻辑 | `quant/features/paper_trading/daily_apply.py`、`state.py`；底层 `quant/paper/` | `paper_apply_daily.py` |
| 研究/回测报告输出目录 | `final work/pipeline/_common.py` → `ensure_report_dir`；`quant/features/ops_orchestration/reports.py` | 跑一次对应 pipeline |

### 日常运维与自动化

| 你想改… | 改这里 | 建议验证 |
|---------|--------|----------|
| 盘前一条龙步骤顺序 | `quant/features/ops_orchestration/morning.py` | `run_morning.py` + `logs/trading/` |
| 仅盘前决策（不拉数、不仿真） | `final work/pipeline/run_daily.py` → `run_daily_prep()` | 单独跑 |
| 非交易日是否跳过 | `ops.yaml` → `schedule.skip_non_trading_days` | 周末跑应 exit 0 |
| 盘中监控间隔 | `ops.yaml` → `monitor.interval_sec`；或 `monitor.py --interval` | `monitor.py --loop` |
| 日内最大回撤告警 | `ops.yaml` → `monitor.max_intraday_drawdown` | 模拟触发看 Webhook |
| 权重偏离阈值 | `ops.yaml` → `monitor.weight_drift_threshold` | 同上 |
| 行情过期秒数 | `ops.yaml` → `monitor.quote_stale_seconds` | 同上 |
| 盘中结束时间 | `ops.yaml` → `monitor.session_end` | 同上 |
| 告警 Webhook 环境变量名 | `ops.yaml` → `alerts.webhook_url_env` | 设 `ALERT_WEBHOOK_URL` 后跑 monitor |
| 告警格式（企微/钉钉） | `ops.yaml` → `alerts.webhook_format`；`quant/ops/alerts.py` | 发一条测试告警 |
| 盘中风控检查逻辑 | `quant/ops/risk_checks.py` | `monitor.py` |
| 盘后复盘内容与输出 | `scripts/eod_review.py` | `eod_review.py` 看 `eod_summary.md` |
| 盘前/监控/日志路径 | `ops.yaml` → `paths.*` | 检查对应目录是否生成 |
| Windows 任务时间与脚本 | `scripts/ops/register_windows_tasks.ps1` | `schtasks /Run /TN QuantMorning` |
| 统一读配置（任意模块） | `quant/common/config.py` | — |

### 实盘与其它

| 你想改… | 改这里 | 建议验证 |
|---------|--------|----------|
| 接入券商下单 | **新建** `quant/broker/`（本项目无现成实现） | 小资金试单 |
| 紧急停盘 / 清仓 | `scripts/emergency_stop.py` → `liquidate_all()` | 仿真环境演练 |
| Tushare Token | 环境变量 `TUSHARE_TOKEN`（推荐）或 yaml（勿提交 Git） | `scripts/_check_tushare_token.py` |
| 旧脚本兼容 import | `final work/pipeline/_common.py` 或改到 `quant.features.*`；`quant.ops.config` → `quant.common.config` | 见上文「旧 import 兼容」 |

### 改完要不要重跑？

| 你改了… | 至少跑 | 上线前额外跑 |
|---------|--------|--------------|
| 仅 `config/data.yaml`（拉数相关） | `fetch_market_data.py` | — |
| `experiment.yaml` 策略/数据 | `run_research.py` → `run_backtest.py` | `checklist.py` |
| `risk_limits` / `costs` / `universe` | `run_backtest.py` | `checklist.py` |
| `ops.yaml`（监控/路径） | `run_morning.py` + `monitor.py`（短跑） | 任务计划试跑 1 天 |
| `quant/strategies` 或 `factors` 代码 | 研究 → 回测 → 质检 | 仿真 ≥ `paper.min_weeks` 周 |
| 仅文档 / 注释 | 无 | — |

---

## 统一启动器 `start.py`

**新手推荐**：在项目根目录只记这一条命令，即可启动 README 中的全部入口脚本。

```powershell
cd E:\aaalianghua
python start.py              # 交互菜单
python start.py --list       # 列出编号与 key
python start.py --pipeline   # 拉数 → 研究 → 回测 → 质检 → 仿真（任一步失败则停止）
python start.py --run morning    # 盘前全流程（日常最常用）
python start.py --run 8          # 同上，按菜单编号
```

| 菜单 key | 对应脚本 | 说明 |
|----------|----------|------|
| `fetch` | `scripts/fetch_market_data.py` | 拉取日线缓存 |
| `realtime` | `scripts/fetch_realtime_quotes.py` | 实时快照（菜单 `r` 可输入代码） |
| `token` | `scripts/_check_tushare_token.py` | 检查 Token |
| `research` / `backtest` / `checklist` / `paper_full` | `final work/pipeline/run_*.py` | 研究流水线 |
| `morning` | `scripts/run_morning.py` | 盘前一条龙 |
| `daily` / `paper_daily` | `run_daily.py` / `paper_apply_daily.py` | 单步盘前 / 仿真日更 |
| `monitor` / `monitor_loop` | `scripts/monitor.py` | 盘中监控（单次 / 循环） |
| `eod` | `scripts/eod_review.py` | 盘后复盘 |
| `emergency` | `scripts/emergency_stop.py` | 紧急停盘模板（需确认 `yes`） |
| `win_tasks` | `scripts/ops/register_windows_tasks.ps1` | 注册 Windows 任务 |

向子脚本传参示例：

```powershell
python start.py --run realtime -- --codes 600519,000001
```

各入口仍可直接 `python scripts/...` 运行；`start.py` 仅为统一入口，不改变业务逻辑。

---

## 快速开始（复制即用）

在项目根目录（PowerShell）：

```powershell
# 1. 依赖
pip install -r requirements.txt

# 2. 可选环境变量
$env:TUSHARE_TOKEN="你的token"          # 无则降级 AkShare/efinance
# $env:ALERT_WEBHOOK_URL="https://..."   # 盘中告警

# 3. 打开启动器（推荐）
python start.py
#    首次选 1 拉数，再选 p 跑研究流水线，日常选 8 盘前全流程

# 或命令行等价：
python start.py --run fetch
python start.py --pipeline
python start.py --run morning
```

拉数完成后，建议在 `final work/config/experiment.yaml` 设置 `data.loader: csv`，加快后续运行。

**盘中 / 盘后：**

```powershell
python start.py --run monitor_loop
python start.py --run eod
python start.py --run realtime -- --codes 600519,000001
```

数据细节：[`docs/real_data_guide.md`](docs/real_data_guide.md)

---

## 每日自动运行（Windows）

### 一日流

| 时段 | 脚本 | 做什么 |
|------|------|--------|
| 07:30 | `fetch_market_data.py` | 更新日线缓存 |
| 08:30 | **`run_morning.py`** | 拉数 → 盘前决策 → 仿真日更 |
| 09:25–15:05 | **`monitor.py --loop`** | 实时价、日内回撤、权重偏离、Webhook |
| 16:05 | **`eod_review.py`** | 成交对比、仿真收益、`eod_summary.md` |

`run_morning` 内部步骤（见 `quant/features/ops_orchestration/morning.py`）：

1. 非交易日 → 跳过并写 `last_run.json`（`ok: true`，避免任务误报）
2. `fetch_market_data.py`
3. `run_daily_prep()`：预检 → 股票池 → 目标权重
4. `run_paper_daily_update()`：按目标权重更新仿真持仓

### 注册任务计划

```powershell
cd E:\aaalianghua
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\ops\register_windows_tasks.ps1
```

创建 `QuantFetch`、`QuantMorning`、`QuantMonitor`、`QuantEod` 四个工作日任务。

手动测试：

```powershell
schtasks /Run /TN QuantMorning
Get-Content logs\trading\2026-06-01.log
Get-Content "final work\reports\ops\last_run.json"
```

说明：[`scripts/ops/README.md`](scripts/ops/README.md) · [`final work/docs/06_ops_runbook.md`](final%20work/docs/06_ops_runbook.md)

### 关键产出路径

| 文件 | 说明 |
|------|------|
| `final work/reports/daily/YYYY-MM-DD/target_weights.csv` | 盘前目标权重（实盘/仿真对照基准） |
| `final work/reports/daily/YYYY-MM-DD/actual_trades.csv` | 仿真成交明细（调仓日） |
| `final work/reports/paper/portfolio_state.json` | 仿真持仓、现金、NAV |
| `final work/reports/paper/nav_history.csv` | 仿真净值历史 |
| `final work/reports/monitor/YYYY-MM-DD/*.json` | 盘中风控快照 |
| `final work/reports/ops/last_run.json` | 最近一次盘前各步骤成功/失败 |
| `final work/reports/daily/YYYY-MM-DD/eod_summary.md` | 盘后复盘摘要 |
| `logs/trading/YYYY-MM-DD.log` | 盘前编排日志 |

---

## 数据从哪来？如何获取？

### 数据源（按配置顺序降级）

在 `config/data.yaml` 的 `sources` 中列出，**前一个失败则尝试下一个**：

| 来源 | 说明 | 账号 |
|------|------|------|
| **tushare** | 有 Token 时优先，前复权日线 | [tushare.pro](https://tushare.pro) |
| **akshare** | 东财/新浪/腾讯等 | 免费 |
| **efinance** | 兜底 | 免费 |

实现：`quant/data/fetchers/` + `quant/data/real_loader.py`  
加载封装：`quant/features/data_ingestion/loader_factory.py`

`experiment.yaml` 还可配置 `metadata`（ST 区间、停复牌、复权因子等，偏 Tushare）。

### 股票池

| `universe` | 含义 |
|------------|------|
| `csi300` | 沪深 300 成分 |
| `csi500` | 中证 500 成分 |
| `custom` | `codes: [600519, 000001]` |

### 标准数据格式

每行 = 某日 × 某股，必填列（`quant/data/loader.py`）：

`date, code, open, high, low, close, volume, amount, adj_factor, is_suspended, is_st, industry`

过滤后增加 `tradeable`。契约：[`final work/docs/02_data_contract.md`](final%20work/docs/02_data_contract.md)

### 两种使用方式

**A. 先缓存再读（推荐）**

```powershell
python scripts/fetch_market_data.py
# → data/prices/prices.parquet
```

`experiment.yaml`：

```yaml
data:
  loader: csv
  csv_dir: data/prices
```

**B. 流程内在线拉取**

```yaml
data:
  loader: real
  universe: csi300
  cache_dir: data/prices
  cache_file: prices.parquet   # 有缓存会先读
```

### 质量门禁

`run_daily_prep` / `run_morning` 自动检查：

- 数据非空  
- 最新日期滞后 ≤ 5 个交易日（`daily.skip_staleness_check: true` 可关）  
- 缺失率 ≤ 5%  

失败则 **exit 1**，当日不应盲目交易。

---

## 策略在哪？如何修改？

### 内置策略

| 策略 | 文件 | 调仓 | 配置名 |
|------|------|------|--------|
| **多因子**（默认） | `quant/strategies/multi_factor.py` | 月末 | `multi_factor` |
| **动量+趋势过滤** | `quant/strategies/momentum_filter.py` | 周末 | `momentum` |
| 指数增强 | `quant/strategies/index_enhance.py` | — | 未接入 `make_strategy` |

因子：`quant/factors/`  
工厂：`quant/features/signal_generation/strategy_factory.py`

### 只改配置（不改代码）

`final work/config/experiment.yaml`：

```yaml
strategy:
  name: multi_factor      # 改为 momentum 切换策略
  n_holdings: 40
  factor_weights:
    mom: 0.4
    low_vol: 0.4
    value: 0.2
```

### 改逻辑或新增策略

1. 修改 `quant/strategies/<name>.py` 的 `generate_signals()`（输出含 `date, code` 与得分列）。  
2. 在 `strategy_factory.py` 注册新 `name`。  
3. 重新跑 research / backtest / checklist。

### 从信号到目标权重

```
策略.generate_signals()
  → signals_to_target_weights()   # quant/features/portfolio_construction
  → apply_limits()                # 读 risk_limits.yaml
  → target_weights.csv
```

成本模型：`final work/config/costs.yaml` → 回测与仿真共用 `make_cost_model()`。

---

## 流水线说明（final work）

| 脚本 | 用途 | 何时跑 |
|------|------|--------|
| `run_research.py` | IC、分组收益 | 改因子/策略后 |
| `run_backtest.py` | 历史净值、换手 | 验证策略 |
| `checklist.py` | 数据、成本压测 | 上线前 |
| `run_paper.py` | **全量**回测写 journal | **每周**审计 |
| `run_daily.py` | 仅盘前目标权重 | 调试单步时 |

**日常生产请用** `scripts/run_morning.py`（= 拉数 + `run_daily` + 仿真日更），不要拆成多条命令忘记仿真更新。

### `run_paper` vs `paper_apply_daily`

| | `run_paper.py` | `paper_apply_daily`（含在 run_morning） |
|--|----------------|----------------------------------------|
| 范围 | 全历史回测 | 当日增量 |
| 用途 | 周频策略审计 | 维护 `portfolio_state.json` 供 monitor |
| 速度 | 较慢 | 较快 |

### 回测与仿真规则（对齐实盘前必读）

- **T 日信号 → T+1 开盘价成交**（`quant/backtest/engine.py`）  
- 涨停不买、跌停不卖、停牌不交易  
- 仿真日更与引擎规则对齐（`quant/features/paper_trading`）  

A 股制度：[`docs/a_share_rules.md`](docs/a_share_rules.md)

---

## 如何接入实盘？

> 本仓库**没有**券商 API。稳定产出是 `target_weights.csv` 与 `portfolio_state.json`；下单、查持仓、对账需自建。

### 推荐上线路径

1. `run_research` / `run_backtest` / `checklist` 结果可接受  
2. `run_paper` 连续 **≥ 8 周**（`paper.min_weeks`）无重大异常  
3. 连续 **3 个交易日** `last_run.json` 中 `"ok": true`  
4. 任务计划 + `monitor` 告警正常  
5. 实现券商层，人工核对首周每一笔成交  

Go-Live：[`final work/docs/06_ops_runbook.md`](final%20work/docs/06_ops_runbook.md)

### 实盘日怎么做（简表）

| 时段 | 动作 |
|------|------|
| 盘前 | 确认 `run_morning` 成功 → 打开 `target_weights.csv` → 与券商持仓算买卖量 |
| 盘中 | `monitor` 告警；必要时 `fetch_realtime_quotes` |
| 盘后 | `eod_review`；对比真实成交与 `actual_trades.csv`（接入券商后） |
| 紧急 | `scripts/emergency_stop.py`（需在 `liquidate_all()` 接入真实卖单） |

### 券商层建议

新建例如 `quant/broker/adapter.py`：

- `get_positions()` / `get_cash()`  
- `place_order(code, side, shares, price_type)`  

输入：`final work/reports/daily/<date>/target_weights.csv`  
输出：成交回报 → 供 `eod_review` 或扩展 `actual_trades.csv`

---

## 配置文件速查

| 文件 | 用途 |
|------|------|
| [`config/data.yaml`](config/data.yaml) | 拉数：股票池、`sources`、实时源、缓存路径 |
| [`final work/config/experiment.yaml`](final%20work/config/experiment.yaml) | `loader`、策略、研究/回测、元数据 |
| [`final work/config/ops.yaml`](final%20work/config/ops.yaml) | 监控间隔、回撤阈值、路径、告警 |
| [`final work/config/universe.yaml`](final%20work/config/universe.yaml) | 流动性、ST/停牌、最少上市天数 |
| [`final work/config/costs.yaml`](final%20work/config/costs.yaml) | 佣金、印花税、滑点 |
| [`final work/config/risk_limits.yaml`](final%20work/config/risk_limits.yaml) | 单票/行业权重上限 |

**环境变量**

| 变量 | 作用 |
|------|------|
| `TUSHARE_TOKEN` | Tushare Pro（推荐环境变量，勿提交仓库） |
| `ALERT_WEBHOOK_URL` | 盘中告警 Webhook（`ops.yaml` 可改 env 名） |

`data.loader` 仅支持：`real` | `csv`。

统一加载：`quant.common.config` 的 `load_data_config()` / `load_experiment()` / `load_ops_config()`。

---

## 命令速查

### 通过 `start.py`（推荐）

| 场景 | 命令 |
|------|------|
| 交互菜单 | `python start.py` |
| 盘前全流程 | `python start.py --run morning` |
| 研究流水线 | `python start.py --pipeline` |
| 仅盘前决策 | `python start.py --run daily` |
| 拉取日线 | `python start.py --run fetch` |
| 仅仿真日更 | `python start.py --run paper_daily` |
| 盘中监控 | `python start.py --run monitor_loop` |
| 盘后复盘 | `python start.py --run eod` |
| 注册任务计划 | `python start.py --run win_tasks` |

### 直接调用脚本（等价）

| 场景 | 命令 |
|------|------|
| 盘前全流程 | `python scripts/run_morning.py` |
| 仅盘前决策 | `python "final work/pipeline/run_daily.py"` |
| 拉取日线 | `python scripts/fetch_market_data.py` |
| 仅仿真日更 | `python scripts/paper_apply_daily.py` |
| 盘中监控 | `python scripts/monitor.py --loop` |
| 盘后复盘 | `python scripts/eod_review.py` |

**已弃用**（`start.py` 菜单第 16 项仍会提示）：`scripts/daily_prep.py` → 请改用 `morning` 或 `daily`。

---

## 常见问题（新手向）

**不想记那么多脚本路径？**  
在项目根目录运行 `python start.py`，用菜单或 `python start.py --list` 查看全部入口。

**没有 Tushare Token 能用吗？**  
可以，自动跳过 Tushare，使用 AkShare / efinance。可用 `python start.py --run token` 检查。

**拉数慢或限流？**  
减小 `max_stocks`；用 `loader: csv`；调大 `config/data.yaml` 的 `sleep_range`。

**`run_morning` 和 `run_daily` 区别？**  
`run_morning` = 交易日检查 + 拉数 + 盘前决策 + 仿真日更 + `last_run.json`；自动化请用前者。

**任务计划显示失败？**  
看 `logs/trading/当日.log` 与 `last_run.json` 的 `steps`；数据预检失败 exit 1 是保护行为。

**非交易日任务会报错吗？**  
不会。`skip_non_trading_days: true` 时正常退出 0。

**可以直接实盘吗？**  
强烈不建议跳过研究、回测、仿真与至少数周自动化观察。

**旧代码 import 报错？**  
优先改 import 到 `quant.features.*`；或继续用 `final work/pipeline/_common.py`、`quant.ops.config` 兼容层（见 [代码架构](#代码架构quantfeatures) 中「旧 import 兼容」）。

---

## 延伸阅读

| 文档 | 内容 |
|------|------|
| [`docs/real_data_guide.md`](docs/real_data_guide.md) | Token、缓存、代码示例 |
| [`final work/README.md`](final%20work/README.md) | 研究流水线简版 |
| [`scripts/ops/README.md`](scripts/ops/README.md) | Windows 任务计划 |
| [`final work/docs/06_ops_runbook.md`](final%20work/docs/06_ops_runbook.md) | 运营与 Go-Live |
| [`final work/docs/02_data_contract.md`](final%20work/docs/02_data_contract.md) | 数据字段契约 |
| [`final work/docs/05_risk_and_execution.md`](final%20work/docs/05_risk_and_execution.md) | 风控与执行 |
| [`docs/a_share_rules.md`](docs/a_share_rules.md) | A 股制度速查 |
| [`docs/runbook.md`](docs/runbook.md) | 实盘 Runbook 模板 |

---

## 许可与风险提示

本项目仅供学习与研究。证券市场有风险，回测与仿真收益不代表未来表现；实盘前请理解策略、数据延迟与交易成本，仅使用可承受损失的资金。
