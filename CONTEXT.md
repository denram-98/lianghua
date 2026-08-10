# Domain Context

## Trading Day Run（交易日运行）

一次盘前决策或开盘执行的可追踪运行。它由唯一 `run_id`、阶段、交易日期和开始时间标识；同一阶段同一时刻只允许一个实例修改实际运行状态。

## Target Weights（目标持仓）

某个明确交易日需要达到的股票权重集合。文件所在目录日期、文件内 `date` 和执行日期必须完全一致，否则不得成交。

## Run Manifest（运行清单）

记录交易日运行身份、步骤结果、产物位置和失败原因的状态文件。运行清单必须原子写入，以免进程中断留下半份状态。

## Strategy Specification（策略规格）

研究与日常运维共用的唯一选股定义，包括因子、因子权重、持仓数和调仓频率。它不包含数据来源或执行方式，唯一配置位于 config/strategy.yaml。

## Rebalance Policy（调仓策略）

把 Strategy Specification 产生的排名转换为 Target Weights 的运行方式。研究与日常运维均使用持有审查：研究逐日回放实际成交状态，日常从持久化 PortfolioState 读取实际持仓；二者不得改变因子定义或权重。

## Financial Snapshot（财务快照）

某只股票在明确公告日后可被 Strategy Specification 使用的一组财务指标，必须保留报告期、公告/修订日期和数据来源，并按 PIT（Point-in-Time）规则对齐到交易日。

## Data Coverage Contract（数据覆盖契约）

一次研究数据请求的权威股票池、交易日范围、bar 频率、来源血缘和最低完整率约束。权威股票池必须在抓取前落盘；股票或日期缺失不得静默缩小样本。停牌只有在存在显式 `is_suspended` 行时才算已解释。契约不满足时，研究和回测必须 fail-closed，并保留机器可读的质量报告。

## Run Card（研究运行卡）

一次正式研究或仿真运行的不可变可信记录，包含运行身份、有效配置、实际数据指纹、Git 工作树、环境、随机种子、状态、错误及产物快照哈希；它不表示 Trading Day Run 的可变执行状态。

## Alpha Bench（因子准入台）

正式因子进入策略前必须通过的统一验证 Module。它在锁定的固定 OOS 上执行截面随机对照，在 OOS 之前执行非重叠 Walk-Forward，并按统一硬门槛把结果分类为 `admitted`、`rejected`、`insufficient_data` 或 `invalid`。多个因子同批评估时必须校正多重比较。

Alpha Bench 的统计结果不覆盖数据可信性：历史股票池、财务公告日或其他 PIT 证据无效时，即使统计门槛通过也必须为 `invalid`。正式研究先保留并哈希全部证据，再 fail-closed；全样本描述性 IC 不属于准入证据。

## Alpha Zoo（候选因子库）

所有候选与正式因子的版本化定义集合。稳定身份为 `factor_id@MAJOR.MINOR.PATCH`；策略使用的 `mom`、`low_vol`、`value` 只是输出别名，不是身份。定义包含计算 Adapter、参数、输入依赖、方向、PIT 要求和变换链，但不包含某次 Alpha Bench 的状态。

一个可准入因子实例由 `factor_ref + parameters_sha256` 唯一确定。改变计算结果、默认参数、方向、PIT 契约或变换链必须升级版本；改变实例参数必须产生新的参数哈希。旧版本或旧参数的 `admitted` 证据不得被新实例继承。

Alpha Bench 分类以不可变准入证据关联到 Alpha Zoo，证据同时记录 Bench Run Card 身份、policy 哈希和报告哈希。向 Alpha Zoo 注册候选因子不会修改 Strategy Specification，也不会使其自动进入正式策略。

## Hypothesis Registry（假设注册表）

正式因子研究的版本化假设集合。稳定身份为 `hypothesis_id@MAJOR.MINOR.PATCH`；每个定义必须包含可解释的预测与机制、登记模式和时间、研究范围、确切的 `factor_ref + parameters_sha256` 绑定，以及可机读的否定条件。修改预测、绑定、协议或否定条件必须升级假设版本，旧实验不得被新版本继承。

一次假设证据由定义哈希、Run Card `run_id`、固定 OOS、Alpha Bench policy/报告哈希、因子状态与指标共同确定。状态只能由证据派生，不能人工写入：数据或 PIT 无效为 `invalid`，证据不足为 `inconclusive`，命中预设否定条件为 `falsified`；Bench 未准入但未命中否定条件只表示 `not_supported`，不等同于证伪。

`prospective` 假设必须在固定 OOS 起点之前登记，否则 fail-closed。当前三个既有因子晚于其 2024 OOS 才补登记，因此明确标为 `retrospective`；快照可以展示反事实求值，但不得声称独立的事前支持。新增因子、版本或参数实例若没有精确假设绑定，正式研究必须失败。组合 `score` 不是 Alpha Zoo 因子，本阶段不伪造其身份。注册表只形成研究证据，不自动修改 Strategy Specification、正式权重或风险限制。

## Factor Exposure Review（因子暴露审查）

对一组确切 `factor_ref + parameters_sha256` 实例在 Alpha Bench 同一固定 OOS 上进行的 shadow 审查。它以权威前瞻收益矩阵为覆盖率分母，计算逐日截面 Rank 相关、相互残差化后的增量 Rank IC，以及按行业分组的因子均值暴露；缺值不得通过内连接静默缩小样本。

因子对分类为 `distinct`、`overlapping_but_incremental`、`redundant_candidate`、`insufficient_data` 或 `invalid`。高相关只表示重叠；只有高相关且至少一侧残差增量 IC 低于冻结门槛时才成为去重候选。数据或 PIT 证据无效时，正式分类必须为 `invalid`，同时保留 counterfactual 分类用于审计。

行业元数据必须符合 PIT；缺少可信 PIT 市值时不得用价格、成交量或当前市值构造规模代理。Factor Exposure Review 只生成证据与人工复核候选，不自动删除 Alpha Zoo 定义，不修改 Strategy Specification、正式权重或风险限制。
## Rebalance Note（调仓说明）

一次调仓事件中某只股票从结构化决策到执行结果的不可变旁路证据。稳定身份由 Run Card `run_id`、信号日、执行日、股票、决策码和执行码共同确定；它关联目标权重、请求数量、成交数量、阻塞原因和账本对账状态。

Rebalance Note 不重新计算选股或风险规则，也不修改 Strategy Specification、Target Weights、PortfolioState 或风险限制。详细成交证据存在时，目标、成交或资金账本无法闭环必须为 `invalid` 并 fail-closed；只有汇总成交的旧向量回测必须明确为 `insufficient_data`，不得伪装成完整执行证据。
## Risk X-Ray（风险透视）

对回测或仿真产生的实际收盘权重路径进行只读风险审查的可信 Module。它记录每个实际正权重仓位，计算 gross/net exposure、现金、持仓数、单票与 Top-N 集中度、HHI、有效持仓数、逐日 PIT 行业暴露、回撤、历史尾部风险、换手、成本、受阻订单和确定性假设压力场景，并与冻结的正式风险限制逐日比较。

Risk X-Ray 将证据状态与风险状态分开：数据/PIT/账本矛盾为 `invalid`，旧汇总成交为 `insufficient_data`，可信限额突破为 `breached`。行业缺失只能左连接为 `UNKNOWN`，不得静默丢弃持仓；没有 PIT 市值或基准收益时不得构造规模或 beta 代理。

Risk X-Ray 不调用风险裁剪重新生成权重，不比较理论目标与实际组合，不自动降仓、调参或修改 Strategy Specification、Target Weights、PortfolioState 和风险限制。正式回测与仿真先冻结证据，随后对 `invalid` 或 `breached` fail-closed。
## Decay Baseline / Decay Monitor（衰减基线 / 衰减监控）

Decay Baseline 是与确切研究对象身份绑定的冻结参照。因子身份必须是已由 Alpha Bench 准入的 `factor_ref + parameters_sha256`，并复用相同固定 OOS、Bench Run Card、policy 哈希和报告哈希；策略身份由 Strategy Specification 的稳定名称与规范配置哈希确定。改变版本、参数或策略配置即产生新的研究对象，不得继承旧基线。

Decay Monitor 是比较冻结基线与其后成熟、非重叠观察窗口的只读可信 Module。因子使用逐日截面 Rank IC，并在窗口之间隔离 `forward_days` 个标签期；策略使用实际仿真日收益。观察只能从固定 OOS 结束后开始，覆盖率不足不得内连接缩样本，未成熟尾窗不得参与分类。

状态分为 `healthy`、`watch`、`decayed_candidate`、`insufficient_data` 和 `invalid`。只有连续多个成熟窗口同时命中冻结衰减门槛时才成为 `decayed_candidate`；它只是 shadow 人工复核信号，`auto_retire=false` 且 `auto_modify_strategy=false`。证据身份不匹配、基线无法与 Alpha Bench 精确对账或覆盖契约无效时必须 fail-closed；衰减候选本身不得自动删除 Alpha Zoo 定义、改变 Strategy Specification、正式权重或风险限制。
## Portfolio Drift Review（三层组合偏差审查）

一次已执行调仓事件的只读策略忠实度证据。三层组合必须使用不同且权威的口径：理论目标是信号日经过股票可交易筛选和正式风险约束后的 Target Weights；可成交目标是执行状态机在 T+1 开盘根据实际旧仓、开盘可信度、停牌/限制、涨跌停、受阻退出与容量暂缓形成的成本前 planned weights；实际仿真组合是成交、成本及日内价格漂移后的收盘权重。

当前项目没有独立保存风险约束前的 raw ideal portfolio，因此不得把风险批准后的 Target Weights 冒充 pre-risk 原始组合。当前成交量参与率限制尚未执行，因此“可成交目标”也不得声称包含市场容量约束。

Portfolio Drift Review 以所有股票的并集和显式 `__CASH__` 行对齐三层组合，不允许内连接缩小股票或日期。它分别归因风险预算被执行归一化覆盖、受阻成交、受阻退出冻结、容量暂缓、可成交资金重分配、成本现金拖累和开盘到收盘价格漂移；无法解释的残差、日期映射矛盾、重复键、账本不一致或实际新增未知持仓必须为 `invalid`。

状态为 `aligned`、`material_drift`、`insufficient_data` 或 `invalid`。状态化 hold-review 与 full paper replay 必须使用执行状态机直接产生的同源快照；旧向量回测没有逐码可成交计划，只能为 `insufficient_data`，不得反推或伪造完整归因。`material_drift` 和 `invalid` 在产物登记后 fail-closed，但审查结果只形成证据，`auto_modify_strategy=false` 且 `auto_modify_execution=false`，不得自动修正 Target Weights、Strategy Specification、风险限制或成交逻辑。