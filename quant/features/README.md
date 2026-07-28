# `quant.features` 业务能力层

`quant.features` 把 `quant/data`、`quant/strategies`、`quant/backtest`、`quant/paper` 等底层模块组合成研究与日常运维可复用的业务能力。根 `start.py`、`research/pipeline/`、`final work/pipeline/` 和 `scripts/` 应优先调用这里的公开入口。

## 模块

| 目录 | 主要公开入口 | 职责 |
|---|---|---|
| `data_ingestion/` | `load_prices_from_experiment`、`build_real_data_loader_from_data_cfg`、`precheck_data`、实时行情工厂 | 按 profile 读取行情、预检和构造实时数据源 |
| `signal_generation/` | `make_strategy`、`generate_strategy_scores` | 注入根共享策略规格并生成信号/每日得分 |
| `portfolio_construction/` | `build_target_weights`、`signals_to_target_weights`、`make_cost_model`、`make_risk_limits` | 信号转目标权重、成本与限额 |
| `paper_trading/` | `run_open_execute`、`run_paper_daily_update`、`load_state` | 开盘仿真执行、账户状态与增量成交 |
| `risk_control/` | `load_risk_limits_dict`、`weight_drift_top5` | 权重限额与盘中偏离 |
| `ops_orchestration/` | `run_daily_prep`、`run_morning_orchestration`、`ensure_report_dir` | 盘前决策、运行清单和按 profile 输出报告 |
| `ops_intraday/` | `run_intraday_adjustment`、`build_intraday_target_weights` | 日常盘中分钟级调整建议与可选仿真应用 |

## Profile 与配置

- `profile="research"`：读取 `research/config/`，报告写入 `research/reports/`。
- `profile="ops"`：读取 `final work/config/`，报告写入 `final work/reports/`。
- 两侧的日线 Strategy Specification 始终由根 `config/strategy.yaml` 注入。
- 日内回测使用 `research/config/experiment_intraday.yaml` 和 `research/intraday/`，属于独立策略分支。

配置加载统一使用 `quant.common.config`，不要在 features 中复制仓库路径或重新实现 YAML 选择逻辑。

## 日常调用关系

```mermaid
flowchart LR
    M["scripts/run_morning.py"] --> MO["run_morning_orchestration"]
    MO --> D["run_daily_prep"]
    D --> DI["data_ingestion"]
    D --> SG["signal_generation"]
    D --> PC["portfolio_construction"]
    X["scripts/run_open_execute.py"] --> PT["paper_trading.run_open_execute"]
    PT --> PDA["run_paper_daily_update"]
    IA["scripts/run_intraday_adjust.py"] --> OI["ops_intraday"]
```

`run_morning_orchestration` 只负责交易日检查、拉数、盘前目标权重和运行清单；实际仿真成交位于 `paper_trading.run_open_execute`。

## 与旧入口的关系

- `final work/pipeline/_common.py` 和 `scripts/*.py` 是日常薄封装。
- `final work/pipeline/run_research.py`、`run_backtest.py`、`run_paper.py` 只转发到 `research/pipeline/`。
- `quant/ops/config.py` 是 `quant.common.config.load_ops_config` 的兼容层。
- `scripts/daily_prep.py` 和 `final work/pipeline/checklist.py` 已弃用，只保留旧调用兼容。

正式命令、配置和产出路径见根目录 [`README.md`](../../README.md)。
