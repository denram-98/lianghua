# 回测研究子项目

`research/` 专用于历史数据构建、因子研究、日线/日内回测和全历史仿真审计。日常选股与仿真运维位于 `final work/` + `scripts/`，两侧共享 `quant/` 核心包，但不共享运行数据和报告目录。

## 与日常运维的边界

| | research | 日常运维 |
|---|---|---|
| Strategy Specification | 根 `config/strategy.yaml` | 根 `config/strategy.yaml` |
| 运行配置 | `research/config/experiment.yaml` | `final work/config/experiment.yaml` |
| 数据 | `data/prices_baostock/` | `data/prices/` |
| 调仓方式 | `hold_review`（有状态历史回放） | `hold_review`（实际持仓状态） |
| 报告 | `research/reports/` | `final work/reports/` |

日线策略的因子、权重、持仓数和调仓频率只允许在根目录 `config/strategy.yaml` 修改。两个运行侧只能改变数据 Adapter、Rebalance Policy、成本、风控和股票池。

## 目录

```text
research/
├── config/
│   ├── data.yaml                  # BaoStock 日线 PIT 历史拉取
│   ├── experiment.yaml            # 可信日线研究配置
│   ├── experiment_intraday.yaml   # 独立日内策略
│   ├── costs.yaml
│   ├── risk_limits.yaml
│   └── universe.yaml
├── intraday/                      # 日内数据与策略工厂
├── pipeline/                      # research/backtest/intraday/paper
├── scripts/fetch_historical.py
├── reports/
└── start.py
```

## 启动器

```powershell
python research/start.py --list
python research/start.py --run fetch
python research/start.py --run research
python research/start.py --run backtest
python research/start.py --run intraday
python research/start.py --run paper
python research/start.py --pipeline
```

根启动器提供等价 key：`fetch_research`、`research`、`backtest`、`intraday`、`paper_full`，以及相同的 `--pipeline`。

研究 pipeline 依次执行 `fetch → research → backtest → paper`，任一步失败就停止。日内回测是独立分支，不包含在 pipeline 中。

## 最短使用路径

先确认本地环境与菜单正常：

```powershell
python -m pytest -q
python research/start.py --list
```

再准备研究行情、coverage 清单和共享财务快照：

```powershell
python research/start.py --run fetch -- --force
python start.py --run fetch
python start.py --run enrich_financials -- --force
```

首次正式运行建议拆开执行：

```powershell
python research/start.py --run research
python research/start.py --run backtest
python research/start.py --run paper
```

证据准备完整后可使用 `python research/start.py --pipeline`。正式入口全部 fail-closed；失败时按以下顺序检查：

1. `research/reports/data_quality/latest_coverage.json`：股票、交易日、来源和停牌解释是否完整；
2. 对应报告目录的 `latest_run_card.json`：运行状态、异常类型、数据/配置/Git 指纹；
3. 同目录 `run_cards/<run_id>/artifacts/`：Alpha Bench、暴露、调仓、风险、衰减和组合偏差明细。

当前 coverage 要求逐交易日的历史成分矩阵、证据收据和行情缓存哈希绑定。行业元数据仍为 `legacy`，所以正式策略的行业暴露与风险审计仍会按设计失败；不要关闭门禁、删除缺失标的或放宽风险限制来绕过。

## 1. 构建历史缓存

```powershell
# 先构建逐日历史成分证据（支持断点续跑）
python start.py --run fetch_membership

python research/scripts/fetch_historical.py

# 调试时只处理少量标的
python research/scripts/fetch_historical.py --max-stocks 5

# 忽略缓存并全量重建
python research/scripts/fetch_historical.py --force
```

配置位于 `research/config/data.yaml`，正式因子研究默认使用 BaoStock 日线 bar。
其中 `start/end` 是一次研究样本的冻结边界，`end` 必须与 PIT 成分证据的
最后交易日一致。需要把研究更新到更晚日期时，先重新运行
`fetch_membership` 生成并核对新收据，再更新 `end` 和行情缓存；不要把
`end` 留空后让同一配置随日期自动变化。

产出：

```text
data/prices_baostock/csi500_membership.parquet
data/prices_baostock/csi500_membership.receipt.json
data/prices_baostock/prices_pit.parquet
data/prices_baostock/prices_pit.coverage.json
```

成分脚本按交易日查询并定期写入 checkpoint，只有请求区间全部完成后才生成哈希收据，不会在两个查询日之间推断成员。行情加载器在抓取前原子写入 `requested` 清单；全部完成后才把实际 Parquet、成分面板和收据的 SHA-256、行数、日期与来源绑定为 `complete`。coverage manifest 当前为 schema v2；旧版缺少状态来源和实际 Parquet 内容核验，会被拒绝而不是自动升级。即使某只股票抓取失败，它仍留在权威集合中，不能通过静默缩小股票池绕过检查。每行保留价格来源 `price_source`、状态来源 `status_source` 与 `fallback_sources`；正式缓存要求价格和 ST/停牌状态两条血缘都达到 100%。

## 数据完整性门禁

`research`、`backtest` 和 `paper` 在策略计算前共享同一个 fail-closed 门禁。门禁检查：

- 权威股票池中的整只股票缺失；
- 股票首次出现后的内部或尾部交易日缺口；
- 已进入样本的股票在某交易日全部缺失；
- 全局、最差截面和最差单股覆盖率；
- `price_source` 行情来源与 `status_source` ST/停牌来源血缘是否均为 100%；
- 停牌是否由显式 `is_suspended=true` 行解释。

失败时不会开始研究或回测，机器可读报告仍会写入：

```text
research/reports/data_quality/latest_coverage.json
```

旧缓存没有权威清单或来源列，会按设计失败。它只供候选 Adapter 的本地工程校验使用，不构成统计证据。使用以下命令构建新的独立缓存与清单后再运行正式研究：

```powershell
python start.py --run fetch_membership
python research/scripts/fetch_historical.py --force
```

本阶段验收标准：缺股票、缺日期或缺来源任一情况都会阻止研究；显式停牌行不视为缺失；完整样本通过；失败报告包含缺失股票、日期和有限数量的缺口样例。

## Run Card / Trust Layer

三个正式入口 `research`、`backtest`、`paper` 每次运行都会生成 Run Card。运行开始时先固定 Python 与 NumPy 随机种子并写入 `running` 状态；正常结束写入 `succeeded`，任意未捕获异常写入 `failed` 和错误类型/消息。

Run Card 记录：

- 唯一 `run_id`、运行类型和起止时间；
- 实际进入研究的 DataFrame 行数、列、类型、日期范围、股票数和 SHA-256；
- 脱敏后的有效配置、配置 SHA-256，以及 strategy/experiment/cost/risk/universe 原文件哈希；
- Git commit、branch、dirty 状态、已跟踪和未跟踪变更文件指纹；
- Python、操作系统、机器架构和已安装包版本；
- 固定随机种子；
- 数据覆盖报告及本次正式产物的 SHA-256。

每个报告目录保留最新卡片：

```text
latest_run_card.json
```

历史卡片和不可变产物副本位于：

```text
run_cards/<run_id>/run_card.json
run_cards/<run_id>/artifacts/
```

敏感配置值不会写入卡片。源报告目录可以继续按原方式覆盖，但历史 Run Card 引用的是冻结副本，因此后续运行不会改变旧产物。`research/config/experiment.yaml` 的 `trust.random_seed` 是正式研究随机种子的唯一配置。

本阶段验收标准：成功与失败运行都必须落卡；相同输入能够得到稳定数据/配置指纹；Git 脏状态必须显式；敏感 token 不得泄露；每个登记产物都有内容哈希和不可变副本；三个正式入口共享同一 Trust Layer，日常运维的 Run Manifest 不受影响。

## 严格 Alpha Bench

正式因子研究由 `quant.research.alpha_bench` 这个深 Module 统一执行，不允许研究入口自行拼装准入判断。它评测共享 Strategy Specification 中所有正权重因子以及组合 `score`，并执行：

- 配置中绝对起止日锁定的固定 OOS；OOS 结束后的数据不参与准入；
- 仅在固定 OOS 之前运行的非重叠 Walk-Forward；每个测试窗尾部 purge `forward_days` 个信号日；
- 在每个 OOS 日期截面内置换因子排名的随机对照；固定种子可复现；
- 同批因子随机检验的 Bonferroni 多重比较校正；
- 信号—标签覆盖率、OOS 有效日数、IC 均值、IC IR、随机 p 值、fold 数、正 fold 比例和 fold IC 中位数硬门槛。

状态只有四种：

- `admitted`：证据充足且所有门槛通过；
- `rejected`：证据充足但至少一个统计门槛失败；
- `insufficient_data`：OOS 日数或 Walk-Forward fold 数不足；
- `invalid`：数据时点证据不可信，例如历史股票池不是 PIT、覆盖契约关闭或财务公告日越界。统计结果仍会保留，但不得准入。

当前固定 OOS 沿用仓库已有声明，为 `2024-01-01` 至 `2024-12-31`，不得随运行日期自动滚动。配置及门槛位于 `research/config/experiment.yaml` 的 `research.alpha_bench`。随机种子来自 `trust.random_seed`。

每次正式研究先写出并由 Run Card 冻结以下机器可读产物，然后执行准入门禁：

```text
alpha_bench_summary.csv
alpha_bench_folds.csv
alpha_bench_random_controls.csv
alpha_bench_report.json
```

任一正式因子不是 `admitted`，`research` 运行都会以 `AlphaBenchAdmissionError` 失败。只有 coverage 清单成功绑定逐日 PIT 历史成分证据与实际行情缓存后，统计结果才可能正式准入。旧缓存上的全样本 IC、分组结果、本地候选校验和预筛仅作工程或描述性证据。

本阶段验收标准：固定 OOS 外数据不能改变结果；相同种子随机对照完全复现；强合成因子可准入、噪声因子被拒绝、缺列因子证据不足；Walk-Forward 不稳定会阻止准入；静态股票池或财务 PIT 越界强制 `invalid`；全部 Bench 产物先登记到 Run Card，再触发 fail-closed 门禁。

## 外部候选因子流程

Vibe-Trading 等外部来源使用独立目录和 Candidate Zoo，不会进入正式
Strategy Specification。推荐顺序：

```powershell
python start.py --run candidate_source_review -- --source-id SOURCE --checkout E:\path\to\repo --license-name MIT --notice-file NOTICE.md
python start.py --run candidate_factor_review -- --source-proposal SOURCE.proposal.yaml --checkout E:\path\to\repo --specification FACTORS.yaml
python start.py --run candidate_source -- --proposal SOURCE.yaml --checkout E:\path\to\repo --notice-file NOTICE.md
python start.py --run candidate_factor_review_finalize -- --prepared-proposal FACTORS.proposal.yaml --preparation-report FACTORS.review.json --reviewed-proposal FACTORS.approved.yaml --checkout E:\path\to\repo
python start.py --run candidate_discover -- --checkout E:\path\to\Vibe-Trading
python start.py --run candidate_discover -- --source-id OTHER_SOURCE --checkout E:\path\to\repo --manifest FACTOR_REVIEW.yaml
python start.py --run candidate_import
python start.py --run candidate_data_audit
python start.py --run candidate_provenance_audit -- --source-checkout SOURCE_ID=E:\path\to\repo
python start.py --run candidate_formula_verify -- --factor-ref IMPORTED_FACTOR@VERSION --fixture REVIEWED_FIXTURE.csv
python start.py --run candidate_adapter_benchmark -- --factor-ref IMPORTED_FACTOR@VERSION
python start.py --run candidate_activation_ready -- --factor-ref IMPORTED_FACTOR@VERSION --pending-hypotheses PENDING.yaml --formula-report FORMULA.json --performance-report PERFORMANCE.json
python start.py --run candidate_activation_decide -- --readiness FACTOR__VERSION.readiness.json --decision approve --decided-by YOUR_NAME --rationale "..."
python start.py --run candidate_activate
python start.py --run candidate_validate
python start.py --run candidate_screen
python start.py --run candidate_bench
python start.py --run candidate_lifecycle
python start.py --run candidate_promote -- --factor-ref FACTOR@VERSION
```

已登记的 Vibe-Trading 不需要重复执行 `candidate_source`。只有增加新开源
仓库时才使用它；该步骤只登记固定来源和 NOTICE，不会发现或导入因子。
非 Vibe 来源使用人工审查清单发现：清单绑定固定 commit 和每个因子文件的
Git blob，命令只核对并生成不可执行草案，不运行外部代码。
`candidate_source_review` 只生成 `decision: pending` 的预审包；它不会
替用户批准许可证，也不能代替后续 `candidate_source` 显式登记。
`candidate_factor_review` 只把人工列出的少量公式绑定到固定文件 Git
blob，并生成结构上不能直接用于 discovery 的 `pending` 包；它不执行
上游代码、不登记来源、不导入因子，也不修改策略。
来源登记后，`candidate_factor_review_finalize` 只允许人工 `review`
字段发生变化，并重新核对准备证据、commit、checkout 和文件 blob；成功时
只生成可供后续显式 discovery 使用的 manifest，不自动发现或导入。
来源审计、公式夹具和适配器性能报告采用不可变证据写入；不同
`evidence_hash` 不能覆盖旧文件。`candidate_activation_ready` 会重新验证
三份报告的哈希，并核对适配器、参数、上游 blob、公式期望/实际输出、
NaN/无穷语义、PIT 上下文、行数、预算与耗时，而不是只相信
`passed: true`。readiness 还会冻结唯一 pending 假设的
`hypothesis_id@version` 和完整定义 SHA-256；人工决定及最终激活都会再次
核对，批准后替换假设版本或内容将被拒绝。缺少这两个字段的旧 readiness
不能用于新批准。readiness 默认使用因子级文件名并禁止不同哈希覆盖；人工
激活决定是一次性记录，已存在时永不覆盖。

Microsoft Qlib 已按用户明确批准完成固定来源登记：commit
`d5379c520f66a39953bad76234a7019a72796fd0`、MIT LICENSE blob
`9e841e7a26e4eb057b24511e7b92d42b257a80e5`，以及实际公式文件
`qlib/contrib/data/loader.py` 的 blob
`4d11f3a34cc1d12728723956c8e9324556eee8e3`。批准范围只包含 KMID2、
RSV20；二者已分别通过冻结公式、来源、性能、假设、readiness 和独立人工
决定，激活为隔离的 `computable 1.0.0`。VSTD20、WVMA20 未导入。两项
真实行情性能门禁分别为 0.416 秒和 0.739 秒，均通过 10 秒预算。十候选
Bench Run ID 为 `20260809T065921Z-candidate_bench-cb8de9146270`，
状态成功、准入 0 个、未准入 10 个；正式策略未修改。原 v2 四公式 pending
包继续作为历史证据保留。

最后一步只复核冻结证据并可记录明确人工决定，不会自动改权重、风险限制
或 `config/strategy.yaml`。完整来源治理、生命周期、参数绑定和命令说明见
[`docs/external_candidate_factors.md`](../docs/external_candidate_factors.md)。
晋升证据和决定按因子及 Candidate Bench run ID 固定；同一 run 的人工决定
不可覆盖，写决定前会重新验证证据哈希。

Candidate Bench 计算滚动纯量价因子时先使用历史成分并集的完整过去行情，
再按每个信号日的 PIT 成分矩阵筛选输出。这样既保留新调入股票在调入前已
公开的历史窗口，也不会把当日指数外股票放进评测截面。

Candidate Bench 的命令成功只表示数据、PIT、校验和证据冻结流程完整，
不表示候选获得统计准入。零个或部分候选准入都是正常结果；每个候选仍以
自己的 `admitted/rejected/insufficient_data/invalid` 状态为准。只有流程
或证据损坏才把 Run Card 标记为失败。

`candidate_lifecycle` 默认只核对最新成功 Run Card、冻结制品、候选 Zoo、
参数哈希和策略哈希；显式追加 `--apply` 才会把参与 Bench 的候选推进到
`admission_evaluated`。它不能生成 `promoted`，也不会修改正式策略。

## Alpha Zoo / 候选因子库

`quant.factors.zoo` 是统一因子注册的深 Module。当前只注册现有正式计算，不扩充因子数量：

| factor ref | 输出别名 | 分类 | PIT | 版本化变换链 |
|---|---|---|---|---|
| `momentum@1.0.0` | `mom` | momentum | 否 | 行业中性化 → 截面 z-score |
| `low_volatility@1.0.0` | `low_vol` | volatility | 否 | 行业中性化 → 截面 z-score |
| `financial_value@1.0.0` | `value` | fundamental | 是 | 财务指标合成 → 行业中性化 → 截面 z-score |

每个 `FactorDefinition` 记录显示名、描述、family、方向、必需列、任选列最低数量、数据依赖、PIT 要求、默认参数、计算 Adapter、输出别名和变换链。`AlphaZoo.compute()` 统一保证：

- 输入与输出的 `date+code` 必须唯一；
- 输出必须且只能是 `date/code/value`，并可转换为数值；
- 输出 key 集合必须与权威输入矩阵完全相同，不允许计算 Adapter 静默缩股或加股；
- 批量计算的输出别名不能冲突；
- 行业中性化与截面标准化属于版本化定义的一部分；
- 财务价值 Adapter 禁止降级为价格 proxy，并要求 Financial Snapshot 的 PIT 证据。

稳定身份是 `factor_id@MAJOR.MINOR.PATCH`，输出别名不是身份。改变计算结果、默认参数、方向、PIT 要求或变换链必须升级版本。实际计算实例还带 canonical `parameters_sha256`；参数映射顺序不影响哈希，但任何参数值变化都会产生新实例。旧版本或旧参数的准入证据不能被新实例继承。同一输出别名存在多个版本时，Alpha Bench 证据必须用 `factor_bindings` 显式选择确切版本，否则 fail-closed。

Alpha Bench 仍是状态事实源。研究入口把 `mom/low_vol/value` 显式映射到确切 factor ref，并生成 `FactorAdmissionRecord`，记录：

- factor ref、输出别名和参数 SHA-256；
- `admitted/rejected/insufficient_data/invalid`；
- Bench Run Card 的 `run_id`；
- Alpha Bench policy SHA-256；
- `alpha_bench_report.json` SHA-256。

本次定义和分类投影写入并由 Run Card 冻结：

```text
alpha_zoo_snapshot.json
```

未参加本次 Bench 的注册版本保持 `candidate`。注册候选不会修改 `config/strategy.yaml`，不会改变正式权重，也不会自动进入研究、仿真或未来执行。新增候选应先注册 Adapter、元数据和版本并通过 Zoo Interface 测试，再单独进入 Alpha Bench；只有用户明确修改 Strategy Specification 后，已准入因子才可能成为正式策略输入。

本阶段验收标准：重复 ref、非法 SemVer、未知 ref、缺输入列、重复 key、输出缩样本、额外列、非数值和别名冲突全部 fail-closed；默认三个 Adapter 与现有正式计算数值等价且不修改输入；参数哈希可复现；新版本不继承旧准入；正式因子未注册时研究失败；Zoo 快照与 Bench 证据一同进入 Run Card；共享 Strategy Specification 保持不变。

## Factor Exposure Review / 因子暴露分析与去重

`quant.research.factor_exposure` 是正式因子实例层的深 Module。它只分析 Alpha Zoo 已绑定的 `factor_ref + parameters_sha256`，并与 Alpha Bench 共用固定 OOS；组合 `score` 不冒充因子实例。

冻结阈值位于 `research/config/experiment.yaml` 的 `research.factor_exposure`，统一检查：

- 每日截面因子 Rank 相关及其绝对均值；
- 一个因子对另一个因子逐日残差化后的增量 Rank IC；
- 行业内因子均值暴露与未知行业覆盖率；
- 相对于权威前瞻收益矩阵的因子对覆盖率和最少有效日期。

正式策略暴露审查要求 PIT 行业元数据；当前 `metadata.provider=legacy`，所以不能形成可信历史行业结论。外部纯量价 Candidate Bench 使用明确的 `industry_review_mode=disabled`：只报告候选之间的相关性、增量 IC 和重复性分类，行业产物为空，绝不读取静态行业后再换个名字宣称“已审查”。没有可信 PIT 市值字段时也不会使用 `close`、`volume`、当前市值或其组合充当规模代理。

每次正式研究输出并由 Run Card 冻结：

```text
factor_exposure_factors.csv
factor_exposure_pairs.csv
factor_exposure_daily_pairs.csv
factor_exposure_industries.csv
factor_exposure_report.json
```

`redundant_candidate` 只表示高相关且至少一侧残差增量 IC 不足，属于人工复核候选。该 Module 的 Interface 明确返回 `auto_modify_strategy=false`，不会删除 Zoo 因子、改权重或修改风险限制。

本阶段验收标准：固定 OOS 外数据不改变结果；重复实例可识别、独立实例保持 `distinct`；低覆盖为 `insufficient_data` 而不是缩样本；未知行业和静态行业证据 fail-closed；所有产物可复现并关联 Run Card 与 Bench 哈希；Strategy Specification 保持不变。

## 2. 因子研究

```powershell
python research/pipeline/run_research.py
```

读取 `research/config/experiment.yaml` 的独立日线 PIT 缓存，然后根据根 `config/strategy.yaml` 计算 IC 和分组收益。主要产出位于：

```text
research/reports/research/<strategy>/
```

包括 Alpha Bench 的四个正式准入产物、`alpha_zoo_snapshot.json`、`hypothesis_registry_snapshot.json`、上述五个 `factor_exposure_*` 产物，以及描述性的 `ic_series.csv`、`ic_summary.csv`、`quantile_returns.csv` 和 `research_report.md`。

正式因子还必须在 `research/config/hypotheses.yaml` 中绑定确切 `factor_ref + parameters_sha256`。新增或改参实例没有假设时会在加载数据前 fail-closed。当前三个既有定义属于回溯登记，快照只保留关系和反事实求值，不把既见 OOS 包装成事前支持证据。假设快照记录定义哈希、Run Card 身份、Bench policy/报告哈希、指标、否定条件求值与派生状态，并由 Run Card 一同冻结。

## 3. 日线历史回测

```powershell
python research/pipeline/run_backtest.py
```

使用共享日线策略和 `hold_review` 调仓策略逐日回放。每次审查读取上一交易日实际成交后的持仓；停牌、涨跌停或缺价造成的未成交会反馈到下一交易日。研究侧股票池、成本和风控配置仍独立管理，产出位于：

```text
research/reports/backtest/<strategy>/
```

除常规净值、换手和交易文件外，还输出 xecution_ledger.csv 与 	arget_weights_history.csv，用于审计每日现金、实际持仓、受阻订单和资金守恒。

## 4. 日内回测

```powershell
python research/pipeline/run_intraday_backtest.py
```

日内回测直接读取原始 5 分钟 bar，不使用根 `config/strategy.yaml`。独立配置为 `research/config/experiment_intraday.yaml`，当前默认策略是 `intraday_momentum`：

- 过去 12 根 bar 的短期动量。
- 每 12 根 bar 调仓。
- 收盘前清仓，不隔夜。
- 下一根 bar 开盘执行。

输出位于：

```text
research/reports/backtest/intraday/<strategy>/
```

新日内策略应在 `quant/strategies/` 实现，并在 `research/intraday/strategy_factory.py` 注册。

## 5. 全历史仿真审计

```powershell
python research/pipeline/run_paper.py
```

该命令会重新执行全历史回测，并把本次结果写入：

```text
research/reports/paper/journal.csv
research/reports/paper/YYYY-MM-DD/latest_run_card.json
research/reports/paper/YYYY-MM-DD/run_cards/<run_id>/artifacts/
```

它不是日常实时模拟盘，也不负责定时。同一天可以重复运行，因此 journal 行数不能直接解释为连续观察周数；建议按自然周安排并人工核对策略和数据版本。

## 财务与 PIT 要求

共享多因子策略默认启用财务价值因子，财务快照位于：

```text
data/financials/financial_snapshots.parquet
```

`research/config/experiment.yaml` 默认要求 PIT 财务覆盖。运行研究或回测前可执行：

```powershell
python scripts/check_cache_health.py
python scripts/enrich_financials.py
```

公告日、修订日和可用滞后必须保留，避免未来函数。

## 兼容入口

旧命令仍会转发到本目录：

```powershell
python "final work/pipeline/run_research.py"
python "final work/pipeline/run_backtest.py"
python "final work/pipeline/run_paper.py"
```

新脚本和自动化应直接使用 `research/pipeline/` 或启动器 key。
## Rebalance Notes / 调仓说明

`quant.research.rebalance_notes` 是决策—执行—账本之间的只读 Trust Layer。它复用目标权重、详细成交和资金账本，不重新运行选股，不改变目标、实际持仓、正式策略或风险限制。

每次历史回测和全历史仿真审计都生成并由 Run Card 冻结：

```text
rebalance_notes.csv
rebalance_events.csv
rebalance_notes_report.json
rebalance_notes.md
```

`rebalance_notes.csv` 为逐股票证据，记录稳定 `note_id`、T 日信号、T+1 执行、结构化决策码、原始可读原因、目标权重、请求/成交数量与金额、阻塞原因、行情来源和对账状态。核心决策码为 `ENTER_TOP_N`、`RETAIN_TOP_N`、`RETAIN_BUFFER` 和 `EXIT_NOT_SELECTED`；执行码区分 `FILLED`、`NO_CHANGE`、`DEFERRED_CAPACITY` 及涨跌停、停牌/受限、数据错误、来源冲突等阻塞状态。

`rebalance_events.csv` 按事件汇总进入、保留、退出、成交、阻塞、换手、成本和资金守恒误差。`rebalance_notes_report.json` 固定 schema、Run Card 身份、产物 SHA-256、证据层级和 `auto_modify_strategy=false`；Markdown 文件供人工复核。

详细成交存在时采用 fail-closed：新目标没有成交或可解释的容量暂缓、阻塞单缺原因/却有成交量、账本成本或阻塞数不一致、NAV 不等于现金加持仓市值、资金守恒超差，均先写出并登记证据，再把运行标为 `invalid` 并阻止成功完成。旧向量回测若只有汇总成交，明确标记 `insufficient_data`，可保留决策说明但不宣称逐股票闭环。

本阶段验收标准：相同输入产生相同 note/event 身份和哈希；每个目标、退出请求和阻塞结果都有记录；阻塞退出造成的新仓暂缓被识别为 `DEFERRED_CAPACITY`；详细成交与账本矛盾 fail-closed；汇总证据不冒充详细证据；四个产物全部进入 Run Card；Strategy Specification 和风险限制保持不变。
## Risk X-Ray / 风险透视

`quant.research.risk_xray` 是实际仿真组合的只读风险可信 Module。它直接审查 `BacktestResult.weights`，不会再次调用 `apply_limits`，因此能够揭示目标权重经过执行归一化、价格漂移或阻塞成交后形成的真实限额突破，而不会用重新裁剪后的权重掩盖问题。

正式历史回测和全历史仿真均生成并由 Run Card 冻结：

```text
risk_xray_positions.csv
risk_xray_daily.csv
risk_xray_industries.csv
risk_xray_breaches.csv
risk_xray_stress.csv
risk_xray_report.json
risk_xray.md
```

`risk_xray_positions.csv` 冻结每个实际正权重 `date+code`，并以左连接保留行业缺失为 `UNKNOWN`。逐日文件记录 gross/net exposure、现金权重、持仓数、最大单票、Top-N 集中度、HHI、有效持仓数、最大行业、未知行业、NAV 索引、回撤、20 日波动、换手、成本、阻塞订单、陈旧估值和资金守恒误差。报告汇总年化波动、最大回撤、历史 VaR/CVaR、最差单日、换手和成本。

结构化突破码包括：

- `SINGLE_WEIGHT_LIMIT_BREACH`
- `INDUSTRY_WEIGHT_LIMIT_BREACH`
- `MIN_HOLDINGS_LIMIT_BREACH`
- `GROSS_LEVERAGE_LIMIT_BREACH`

Risk X-Ray 有两个执行 Adapter：正式 `hold_review` 读取详细成交与账本并核对成交成本、阻塞数、持仓数、换手、NAV 和资金守恒；旧向量回测只能提供汇总成交，因此执行证据为 `insufficient_data`，但实际权重仍会接受限额审查。

压力文件在最新实际组合上计算市场统一下跌、最大行业冲击和最大单票冲击。它们是冻结假设下的确定性诊断，不是概率预测、容量回测或可成交冲击模型。没有 PIT 市值和基准收益时，规模和 beta 暴露保持 `unavailable`，不得使用价格、成交量或当前市值代理。

证据状态和风险状态独立：行业/PIT 缺失、正权重仓位缺少同日元数据、账本矛盾为 `invalid`；收益历史或执行明细不足为 `insufficient_data`；可信证据证明正式限额突破为 `breached`。正式流水线先写出全部产物并登记 Run Card，再对 `invalid` 或 `breached` fail-closed。当前 `metadata.provider=legacy`，所以行业数字只保留为 counterfactual，正式行业结论会按设计为 `invalid`，直到补齐 date×code PIT 行业证据。

本阶段验收标准：输入不被修改；实际权重不得为负、重复或非有限值；正权重股票不因行业缺失被静默删除；首次建仓前纯现金日不误报最少持仓，但建仓后持仓不足必须突破；真实 100% 单票能够触发单票和最少持仓突破；详细成交与账本矛盾 fail-closed；汇总执行不冒充详细证据；压力结果、身份和哈希完全可复现；七项产物进入 Run Card；Strategy Specification、目标生成、执行实现和正式风险限制均保持不变。
## Decay Monitor / 因子与策略衰减监控

`quant.research.decay_monitor` 以一个公共 Interface 和两个 Adapter 统一监控因子与策略，但不让研究层反向控制正式策略：

- Factor Adapter 绑定 Alpha Zoo 的确切 `factor_ref + parameters_sha256`、`FactorAdmissionRecord` 和 Alpha Bench 汇总，重新计算固定 OOS 的逐日截面 Rank IC，并要求基线天数、均值、标准差和 IR 与 Bench 精确对账；
- Strategy Adapter 绑定策略名称和规范配置 SHA-256，以回测或仿真的实际日收益构造相同固定 OOS 基线。

冻结阈值位于 `research/config/experiment.yaml` 的 `research.decay_monitor`。观察窗口严格晚于固定 OOS，按固定交易日数形成成熟、非重叠窗口；因子窗口之间额外跳过 `forward_days` 个日期，防止标签期重叠。未成熟尾窗不参与判断。窗口同时记录均值比、IR 比、正值率下降与覆盖率；覆盖率不足为 `invalid`，不会通过删除缺失日缩小分母。

正式研究输出因子衰减证据，历史回测和全历史仿真输出策略衰减证据，并由各自 Run Card 冻结：

```text
decay_monitor_baselines.csv
decay_monitor_windows.csv
decay_monitor_daily.csv
decay_monitor_status.csv
decay_monitor_report.json
decay_monitor.md
```

`healthy` 表示成熟窗口保持在冻结警戒线以上；最新窗口进入警戒或单次衰减为 `watch`；只有至少两个连续成熟窗口命中衰减门槛才是 `decayed_candidate`。基线或成熟窗口不足为 `insufficient_data`，身份、准入、Alpha Bench 对账、覆盖或外部 PIT/数据完整性证据有问题为 `invalid`。

流水线先写出六项产物并登记 Run Card，再对 `invalid` fail-closed。`insufficient_data` 和 `decayed_candidate` 会被明确保留给人工研究复核，但不会自动失败为策略淘汰，更不会修改 Alpha Zoo、Strategy Specification、目标权重、执行行为或风险限制。是否退役因子或策略仍需新的显式研究决策和重新通过 Alpha Bench。

本阶段验收标准：固定 OOS 基线与 Alpha Bench 指标精确一致；版本、参数或策略配置变化会改变身份和报告哈希；观察只发生在 OOS 之后；因子窗口执行标签期隔离；部分尾窗不影响状态；权威日期缺失不能静默缩样本；连续两窗恶化才产生候选；输入不被修改；六项产物完全可复现并进入 Run Card；任何状态都保持 `auto_retire=false` 和 `auto_modify_strategy=false`。

## Portfolio Drift Review / 理论目标—可成交目标—实际组合偏差

`quant.research.portfolio_drift` 是三层组合策略忠实度的只读 Deep Module。它的单一 Interface 接受不同执行证据 Adapter，将事件统一为 `signal_date + execute_date + code`，加入显式现金行后计算逐码 signed drift、半 L1 tracking distance、最大单票偏差和结构化归因。

三层口径严格限定为：

- 理论目标：组合构建输出的风险批准 Target Weights。它已经包含信号日可交易筛选与 `apply_limits`，不是风险约束前的 raw ideal portfolio；
- 可成交目标：`apply_daily_rebalance_detailed` 在执行日开盘直接冻结的 `planned_w`，包含实际旧仓、可信开盘价、停牌/ST、涨跌停、受阻退出、容量暂缓及剩余预算重分配；
- 实际组合：同一状态机在成交、成本及当日价格漂移后形成的收盘权重，并与 ledger 的现金、持仓市值、NAV 和持仓数对账。

真实 Adapter 有两个：`stateful_hold_review` 使用有状态持仓审查重放；`full_paper_replay` 使用全历史现金/股数状态机。二者都从执行 Module 的同一 Seam 获取只读快照，不在研究层复制或反推成交算法。旧 `vector_backtest` 没有逐股票执行计划，只能返回 `insufficient_data`，不能用汇总 turnover/blocked count 冒充完整归因。

冻结门槛位于 `research/config/experiment.yaml` 的 `research.portfolio_drift`。每次正式回测或全历史仿真生成并由 Run Card 冻结：

```text
portfolio_drift_positions.csv
portfolio_drift_events.csv
portfolio_drift_attribution.csv
portfolio_drift_report.json
portfolio_drift.md
```

主要归因码包括：

- `RISK_BUDGET_OVERRIDE`：执行层把风险批准目标总权重重新归一化，覆盖原现金预算；
- `BLOCKED_LIMIT_UP`、`BLOCKED_LIMIT_DOWN`、`BLOCKED_SUSPENDED_OR_RESTRICTED`、`BLOCKED_DATA_ERROR`、`BLOCKED_SOURCE_CONFLICT`；
- `DEFERRED_CAPACITY`：受阻退出占用目标持仓名额，新进入标的被暂缓；
- `EXECUTABLE_REDISTRIBUTION`：可成交部分按剩余资金重新分配；
- `COST_CASH_DRAG`；
- `OPEN_TO_CLOSE_PRICE_DRIFT`。

所有层按股票并集和 `__CASH__` 对齐。目标、执行快照、成交、实际权重或 ledger 缺失/重复/矛盾，受阻成交无原因或产生 fill，实际正权重没有执行快照，以及 gross、现金或持仓数无法对账，均为 `invalid`。超过冻结 L1 或单票门槛为 `material_drift`。两者都先写产物并登记 Run Card，再 fail-closed；审查不会自动修改策略、风险限制、目标或执行。

当前状态机中存在一个应由本 Module 忠实揭示、但本阶段不顺手修复的行为：风险批准目标总权重小于 100% 时，执行层会重新归一到近满仓。例如单票目标 10% 可变成接近 100% 的可成交目标；它会被归因为 `RISK_BUDGET_OVERRIDE` 并触发偏差门禁。后续是否修改执行语义必须作为独立、明确授权的能力处理。

本阶段验收标准：状态化两种 replay 直接暴露同源执行快照且不改变旧成交结果；T 信号严格映射 T+1 执行；最后一个无后续交易日的信号不误报；股票并集和现金不被内连接删除；风险预算归一化、受阻、暂缓、成本和价格漂移分层归因；向量回测明确降级；输入不被修改；五项产物及哈希可复现并进入 Run Card；Strategy Specification、正式风险限制和成交决策保持不变。
