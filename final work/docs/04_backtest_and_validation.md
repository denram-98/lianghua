# 04 回测与验证

## 1. 执行

```bash
python "final work/pipeline/run_backtest.py"
```

产出：`reports/backtest/<strategy_name>/`（含 `summary.csv`、`nav.csv`、`report.md`）

历史模拟盘审计：

```bash
python research/pipeline/run_paper.py
```

额外产出 `paper_ledger.csv` 和 `paper_trades.csv`。前者逐日记录现金、
持仓市值、净值和守恒误差；后者区分 `filled` 与 `blocked`，并记录实际
成交股数、请求股数和成本。

## 2. 回测假设（与引擎一致）

| 假设 | 值 |
| --- | --- |
| 信号生成日 | T |
| 成交日 | T+1 开盘价 + 滑点 |
| 收益计算 | 前复权 close |
| 成本 | `config/costs.yaml` |

## 3. 偏差检查清单

运行 `pipeline/checklist.py` 前，人工确认：

- [ ] 信号未用 `close[t]` 在 `t` 日成交（引擎已 T+1 开盘成交）
- [ ] 股票池按**当日** `tradeable` 过滤，非今日成分回溯
- [ ] 涨跌停 / 停牌日未强行换手
- [ ] `paper_ledger.csv` 的 `conservation_error` 全部在容差内
- [ ] 报告含年化换手与最大回撤

## 4. 稳健性压测

| 压测 | 方法 | 通过标准 |
| --- | --- | --- |
| 成本翻倍 | `checklist.py` | 年化收益仍 > 0 |
| 参数扰动 | 手动改 `n_holdings` ±20% | Sharpe 衰减 < 50% |
| 时间切分 | 改 `data.start/end` | 样本外 Sharpe > 0.5 |

## 5. Walk-forward（可选）

```python
from quant.backtest import walk_forward
# 使用 rolling / expanding 窗口做样本外验证
```

## 6. 验收

- [ ] 回测报告生成
- [ ] `checklist.py` 全项通过
- [ ] 样本外区间结果单独记录
