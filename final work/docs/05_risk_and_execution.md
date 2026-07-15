# 05 风控与执行

## 1. 设计原则

> **信号决定"想要的"，风控决定"允许的"。**

- 信号：`quant.strategies.*.generate_signals`
- 权重裁剪：`quant.risk.apply_limits`（`config/risk_limits.yaml`）
- 成交模拟：`quant.backtest.BacktestEngine`

## 2. 风控限额

| 限额 | 配置键 | 默认 |
| --- | --- | --- |
| 单票上限 | `max_single_weight` | 5% |
| 行业上限 | `max_industry_weight` | 25% |
| 最少持仓 | `min_holdings` | 20 |
| 总杠杆 | `gross_leverage` | 1.0 |

## 3. 执行约束（A 股）

| 约束 | 实现位置 |
| --- | --- |
| T+1 | `BacktestEngine.enforce_t_plus_1` |
| 涨停不可买 | 引擎 `_infer_tradeable` |
| 跌停不可卖 | 同上 |
| 停牌 | `tradeable=False` |
| 流动性 | `max_participation`（默认 10% 日成交量） |

## 4. 成本模型

```yaml
# config/costs.yaml
commission: 0.00025   # 双边
stamp_tax: 0.001      # 卖出单边
slippage_bps: 10.0
```

## 5. 验收

- [ ] 任意调仓日单票权重 ≤ 配置上限
- [ ] 行业集中度在限额内
- [ ] 成本翻倍压测通过（`checklist.py`）
