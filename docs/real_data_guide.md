# 真实行情接入指南

本仓库借鉴 [daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis) 的**多源降级、节流拉取、指数成分股**等思路，在 `quant/data` 中提供可复用的真实数据层，并与回测/因子流程无缝对接。

## 1. 安装依赖

```bash
pip install -r requirements.txt
```

需要：`tushare`、`akshare`、`efinance`、`exchange-calendars`、`pyarrow`。

### Tushare Token（可选，推荐有 Token 时使用）

1. 在 [tushare.pro](https://tushare.pro) 注册并获取 Token  
2. 任选一种配置方式：

```bash
# 方式 A：环境变量（推荐）
set TUSHARE_TOKEN=你的token        # Windows CMD
$env:TUSHARE_TOKEN="你的token"     # PowerShell

# 方式 B：config/data.yaml
# tushare_token: "你的token"
```

3. `config/data.yaml` 中 `sources` 列表把 `tushare` 放在最前（已默认）  
4. 无 Token 时程序会自动跳过 Tushare，降级到 AkShare / efinance

**注意**：免费账户约 80 次/分钟、每日请求有限；拉取大量股票时请控制 `max_stocks`。

财务指标有独立的多源 Adapter：优先 Tushare；未配置 Token 时自动使用 AkShare/东方财富。运行：

```bash
python scripts/enrich_financials.py --force
python scripts/check_cache_health.py
```

第一条命令会刷新 research/ops 股票并集，将不可变公告版本保存到 `data/financials/financial_snapshots.parquet`，再按公告/修订日期 + 1 日做 PIT 对齐；第二条命令检查最新截面覆盖率和血缘列。

## 2. 拉取并缓存（推荐）

```bash
# 默认：沪深300成分股，最多 50 只（可在 config/data.yaml 修改）
python scripts/fetch_market_data.py

# 指定股票
python scripts/fetch_market_data.py --universe custom --codes 600519,000001

# 强制重新拉取
python scripts/fetch_market_data.py --force
```

产出：`data/prices/prices.parquet`

## 3.1 拉取实时快照（非日线）

```bash
# 指定代码
python scripts/fetch_realtime_quotes.py --codes 600519,000001

# 走股票池（默认取 config/data.yaml 的 universe）
python scripts/fetch_realtime_quotes.py --universe csi300 --max-stocks 30
```

实时层支持：`source_priority`（优先级）、`enable_circuit_breaker`（熔断）、`supplement_missing_fields`（缺失字段补齐）、`quote_cache_ttl_seconds`（短缓存）。

产出：`reports/realtime/quotes.csv`

## 4. 在流程中使用

### final work

编辑 `final work/config/experiment.yaml`：

```yaml
data:
  loader: csv          # 使用缓存
  csv_dir: data/prices
```

或在线拉取（较慢）：

```yaml
data:
  loader: real
  universe: csi300
  max_stocks: 30
```

### 代码中

```python
from quant.data import RealDataLoader, CSVLoader, clean_prices

# 方式 A：读缓存
prices = CSVLoader("data/prices").load_prices("2022-01-01", "2024-12-31")

# 方式 B：在线多源拉取
prices = RealDataLoader(universe="csi300", max_stocks=50).load_prices("2022-01-01", None)
prices = clean_prices(prices)
```

## 5. 与 daily_stock_analysis 的对应关系

| 对方能力 | 本仓库实现 |
| --- | --- |
| 多源行情降级 | `quant/data/fetchers/` + `MultiSourceFetcher` |
| Tushare Pro（Token） | `TushareSource`（前复权 `pro_bar`） |
| AkShare 东财/新浪/腾讯 | `AkshareSource` |
| efinance 备选 | `EfinanceSource` |
| 指数成分股池 | `resolve_universe("csi300")` |
| ST / 行业元数据 | `build_metadata_maps`（尽力而为） |
| 交易日历 | `quant/data/calendar.py` |
| 本地缓存 | `RealDataLoader` → parquet |
| LLM 分析 / 推送 | **未纳入**（保持量化研究边界） |

## 6. 注意事项

- 请控制 `max_stocks` 与请求频率，避免数据源限流。
- 前复权价由数据源提供，`adj_factor` 默认 1.0。
- 停牌近似为 `volume <= 0`；ST 来自名称匹配，非 100% 精确。
- 行业映射仅拉取部分板块，未覆盖的标的为 `UNKNOWN`。
