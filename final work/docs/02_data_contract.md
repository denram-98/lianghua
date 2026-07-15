# 02 数据契约与质量门禁

## 1. 必填字段

与 [`quant/data/loader.py`](../../quant/data/loader.py) 的 `REQUIRED_COLUMNS` 对齐：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `date` | datetime | 交易日 |
| `code` | str | 证券代码 |
| `open/high/low/close` | float | OHLC（信号用复权价） |
| `volume` | int | 成交量（股） |
| `amount` | float | 成交额（元） |
| `adj_factor` | float | 复权因子 |
| `is_suspended` | bool | 是否停牌 |
| `is_st` | bool | 是否 ST |
| `industry` | str | 行业分类 |

`build_universe` 会新增 `tradeable` 列。

## 2. 数据质量门禁

运行 `pipeline/checklist.py` 或盘前 `run_daily.py` 时自动检查：

| 检查项 | 阈值 | 失败处理 |
| --- | --- | --- |
| 数据非空 | 必须 | 中止流程 |
| 最新日期滞后 | ≤ 5 个交易日 | 告警并中止 |
| 字段缺失率 | ≤ 5% | 中止 |
| 必填列完整 | 100% | 中止 |

## 3. A 股规则映射

| 规则 | 数据层 | 回测/执行层 |
| --- | --- | --- |
| T+1 | — | `BacktestEngine.enforce_t_plus_1` |
| 停牌 | `is_suspended` | `tradeable=False` |
| ST | `is_st` | universe 剔除 |
| 涨跌停 | — | 引擎内涨停不买、跌停不卖 |
| 复权 | `adj_factor` | `clean_prices` 处理 |
| 成本 | — | `config/costs.yaml` → `CostModel` |

完整速查：[`docs/a_share_rules.md`](../../docs/a_share_rules.md)

## 4. 切换真实数据

**方式 A（推荐）：先缓存再读**

```bash
python scripts/fetch_market_data.py
```

**方式 B：流程内在线拉取**

`experiment.yaml` 设置 `loader: real`（多源：akshare → efinance）。

**使用缓存回测**

1. 确认存在 `data/prices/prices.parquet`
2. `experiment.yaml`：`loader: csv`，`csv_dir: data/prices`
3. 重新运行 `run_research.py` → `run_backtest.py`

配置说明见 [`docs/real_data_guide.md`](../../docs/real_data_guide.md)。

## 5. 验收

- [ ] 字段与上表一致
- [ ] 质量门禁脚本通过
- [ ] 可交易池比例在合理区间（通常 40%–80%）
