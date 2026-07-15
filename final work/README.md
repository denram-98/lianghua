# 日常运维（盘前 / 仿真 / 监控）

本目录负责 **日常选股与仿真成交**，与回测研究子项目 [`research/`](../research/README.md) 分离。

## 配置

| 文件 | 用途 |
|------|------|
| `config/experiment.yaml` | 盘前策略、`data/prices` 日线缓存 |
| `config/ops.yaml` | 监控、告警、路径 |
| `config/costs.yaml` / `risk_limits.yaml` / `universe.yaml` | 成本、风控、股票池 |

## 常用命令

```powershell
# 增量拉数（07:30 任务）
python scripts/fetch_market_data.py --morning

# 盘前目标权重（08:30）
python scripts/run_morning.py

# 开盘仿真成交（09:31）
python scripts/run_open_execute.py

# 盘中分钟级调整建议（默认不改持仓）
python scripts/run_intraday_adjust.py

# 盘中分钟级调整并应用到仿真持仓
python scripts/run_intraday_adjust.py --apply

# 按配置间隔持续运行至收盘
python scripts/run_intraday_adjust.py --loop --apply

# 仅生成目标权重
python "final work/pipeline/run_daily.py"
```

## 盘中分钟级调整

日常 ops 的日内逻辑与 `research/` 日内回测隔离，配置在 `final work/config/ops.yaml` 的 `intraday_adjust` 段。

默认流程：

1. 读取当日 `target_weights.csv` 和当前仿真持仓。
2. 拉实时行情，按 `price / open_price - 1` 计算日内变化。
3. 对盘前目标权重做轻量覆盖：强势加权、弱势减仓、跌破阈值退出。
4. 写入 `final work/reports/daily/YYYY-MM-DD/intraday_target_weights_HHMMSS.csv`。
5. 仅在命令加 `--apply` 或配置 `apply_to_paper: true` 时，才更新 `portfolio_state.json`。

这套逻辑只影响日常仿真状态，不读取 `research/config/experiment_intraday.yaml`。

## 报告产出

- `reports/daily/` — 每日 target_weights、成交明细
- `reports/paper/` — 仿真持仓状态（portfolio_state.json）
- `reports/monitor/` — 盘中风控快照
- `reports/ops/` — last_run.json

## 回测研究

历史回测、因子 IC、BaoStock 全量数据请使用 **`research/`** 子项目，勿与本目录混用数据路径。
