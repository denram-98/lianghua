# 03 因子研究流程

## 1. 流程步骤

```mermaid
flowchart LR
    loadData[LoadPrices] --> clean[clean_prices]
    clean --> universe[build_universe]
    universe --> factors[ComputeFactors]
    factors --> ic[ComputeIC]
    ic --> quantile[QuantileReturns]
    quantile --> report[SaveReport]
```

## 2. 执行

```bash
python "final work/pipeline/run_research.py"
```

产出目录：`reports/research/<strategy_name>/`

| 文件 | 内容 |
| --- | --- |
| `ic_series.csv` | 逐日截面 IC |
| `ic_summary.csv` | IC 均值、标准差、IR |
| `quantile_returns.csv` | 五分组累计收益 |
| `research_report.md` | 人类可读摘要 |

## 3. 研究规范

### 3.1 避免未来函数

- 因子在 `t` 日收盘后可知，**收益预测**用 `t+1` 至 `t+N` 的前瞻收益
- 财务因子须按公告日滞后（接入真实数据时）

### 3.2 样本划分

| 区间 | 用途 |
| --- | --- |
| 2019–2021 | 样本内（调参仅参考） |
| 2022–2023 | 验证集 |
| 2024 | 样本外 |

在 `experiment.yaml` 中调整 `data.start` / `data.end` 做切分实验。

### 3.3 因子评估标准

- IC 均值 > 0.02 且 IR > 0.3 → 可进入回测
- 分组收益单调（Q5 > Q4 > … > Q1）→ 逻辑可信
- 换行业 / 换市值分组后 IC 衰减 < 50% → 稳健

## 4. 验收

- [ ] `run_research.py` 无报错完成
- [ ] IC 摘要已存档
- [ ] 能解释因子经济含义与失效场景
