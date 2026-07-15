# quant.features — 按业务功能聚合

## 模块约定

| 目录 | 对外入口 | 说明 |
|------|----------|------|
| `data_ingestion/` | `load_prices_from_experiment`, `build_real_data_loader_from_data_cfg`, `precheck_data` | 行情与实时数据 |
| `signal_generation/` | `make_strategy` | 策略实例 |
| `portfolio_construction/` | `signals_to_target_weights`, `make_cost_model`, `make_risk_limits` | 目标权重与约束 |
| `paper_trading/` | `run_paper_daily_update`, `load_state` | 仿真盘增量调仓 |
| `risk_control/` | `load_risk_limits_dict`, `weight_drift_top5` | 风控与偏离 |
| `ops_orchestration/` | `run_daily_prep`, `run_morning_orchestration` | 盘前编排 |

## 与旧目录关系

- `quant/data`、`quant/strategies` 等仍为底层实现，features 负责编排与去重。
- `final work/pipeline/_common.py` 与 `scripts/*.py` 为薄封装，便于旧命令与任务计划兼容。

重构说明与正式命令入口见根目录 [README.md](../../README.md)（「代码架构」「命令速查」「旧 import 兼容」）。
