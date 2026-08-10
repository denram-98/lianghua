# 外部候选因子体系

外部因子只提供研究候选，不属于正式策略。目录加载、计算和校验均不得
修改 `config/strategy.yaml`、正式权重、风险限制或日常仿真状态。

## 当前边界

- 正式因子继续由 `build_default_alpha_zoo()` 注册。
- 外部候选由 `research/config/external_factors.yaml` 单独登记。
- Candidate Zoo 只接受代码内显式白名单中的本地适配器，不执行 YAML
  指定的任意 Python 路径，也不下载或导入上游代码。
- `allowed_in_strategy` 必须为 `false`，否则目录加载立即失败。
- 首批候选全部标为 `retrospective`，不能把已观察的历史区间称为独立的
  事前证据。

## 来源与身份

目录 schema v2 要求每个来源固定完整 Git commit、许可证路径、许可证
Git blob、本地 NOTICE 和观察日期。每个候选必须记录上游 ID、上游路径、
Git blob SHA、公开公式来源、本地适配器、输入依赖、参数和生命周期。
若上游因子又声明改编自另一个代码库，必须在 `secondary_attributions`
固定其仓库、commit、代码 blob、许可证路径与许可证 blob；声明冲突未
解决时只能停留在发现/导入阶段，不能进入可计算白名单。

候选稳定身份采用：

```text
external_<source-or-family>_<name>@MAJOR.MINOR.PATCH
```

改变公式、方向、默认参数、输入/PIT契约或变换链必须升级版本。改变实例
参数会由现有 AlphaZoo 产生新的 `parameters_sha256`。

## 生命周期

```text
discovered → imported → computable → validated → bench_candidate
           → admission_evaluated → promoted / archived
```

生命周期描述工程与研究进度；Alpha Bench 的 `admitted`、`rejected`、
`insufficient_data`、`invalid` 描述统计准入证据，两者不得混用。

`promoted` 也不等于自动入选。正式晋升还必须：

1. 锁定版本和参数；
2. 在 `research/config/hypotheses.yaml` 精确登记假设；
3. 通过数据/PIT、Alpha Bench、暴露与重复性审查；
4. 由用户明确决定修改 Strategy Specification；
5. 重新运行正式研究、回测、风险与组合偏差审计。

## 首批候选

当前固定 Vibe-Trading commit
`c3b33d33836f02b8a1cadade992204b2236b15b4`，已独立实现六个纯量价候选：

- BAB 等权市场低贝塔代理；
- 52周高点动量；
- Amihud非流动性代理（忠实保留上游 `close * volume` 口径，不冒充实际
  成交额序列）；
- 21日短期反转；
- 60日收益负偏度；
- 60日成交量增长反转代理（不冒充经典 CMA）。

它们只依赖日线 `close`、`close + volume` 和逐日 PIT 成分标记。目录
schema v4 固定 NOTICE 内容哈希，并继续要求所有逐日横截面标准化只使用
同日真实成员。输出保持
权威 `date + code` 矩阵，不使用行业或财务代理。

## 上游发现与导入草案

### 新来源准入

Vibe-Trading 已经登记。若以后加入另一个 GitHub 开源项目，先准备已检出到
固定 commit 的干净 checkout 和 NOTICE 草案。可以让系统自动提取完整 commit、
origin、许可证 blob 和 NOTICE SHA-256，并生成默认未批准的提案：

```powershell
python start.py --run candidate_source_review -- `
  --source-id example_source `
  --checkout E:\path\to\fixed-checkout `
  --license-name MIT `
  --notice-file path\to\draft_NOTICE.md
```

输出固定写成 `decision: pending`、`onboarding_authorized: false`，不能直接
登记。人工阅读许可证和 NOTICE 后，必须亲自把审查人、带时区时间、结论和
理由补齐。随后才用完成审查的提案生成来源准入计划：

```powershell
python start.py --run candidate_source -- `
  --proposal path\to\source_proposal.yaml `
  --checkout E:\path\to\fixed-checkout `
  --notice-file path\to\reviewed_NOTICE.md
```

在来源审查期间可以先固定少量候选公式文件，但不能把预审冒充已签字的
discovery manifest。准备一个只写候选身份、路径、公式和数据需求的输入
YAML，然后运行：

```powershell
python start.py --run candidate_factor_review -- `
  --source-proposal path\to\source.proposal.yaml `
  --checkout E:\path\to\fixed-checkout `
  --specification path\to\factor_review_input.yaml
```

命令从干净 checkout 自动提取每个文件的 Git blob，输出
`review.decision: pending`、`discovery_authorized: false` 的因子待审包。
它不执行上游代码，不登记来源，不生成可用 discovery inventory，也不修改
候选目录、假设登记或正式策略。待审包故意采用与正式人工 review manifest
不同的结构，因此误传给 `candidate_discover` 会被拒绝。

人工审查时应复制待审提案，只填写 `review` 下的 `decision`、
`reviewed_by`、带时区 `reviewed_at` 和 `rationale`，不得直接改候选公式。
来源已经通过 `candidate_source --apply` 登记后，使用准备提案、原始准备
报告和人工审查副本完成 finalization：

```powershell
python start.py --run candidate_factor_review_finalize -- `
  --prepared-proposal path\to\factor_review.proposal.yaml `
  --preparation-report path\to\factor_review.review.json `
  --reviewed-proposal path\to\factor_review.approved.yaml `
  --checkout E:\path\to\fixed-checkout
```

finalization 会重新核对准备报告哈希、来源登记、commit、干净 checkout 和
所有文件 blob，并确认除 `review` 外没有任何字段变化。成功后只生成正式
人工 review manifest 和 finalization 证据；不会自动运行 discovery、导入、
适配、Bench、晋升或修改策略。产生的 manifest 才能显式传给：

```powershell
python start.py --run candidate_discover -- `
  --source-id SOURCE `
  --checkout E:\path\to\fixed-checkout `
  --manifest path\to\factor_review.manifest.yaml
```

默认不会写目录。确认后显式追加 `--apply`，命令会把来源定义、NOTICE 和
应用收据作为同一可回滚事务写入；提交后再次加载目录并再次核验 checkout。
来源准入不会扫描代码、不会导入因子，且导入前后候选数量、可计算集合和
正式策略必须完全不变。重复 source ID、重复仓库、许可证未批准、NOTICE
哈希不一致、checkout 不干净或 commit/origin 不匹配都会停止。

### 固定 checkout 发现

先把上游仓库检出到目录，并切换到目录中固定的完整 commit。随后执行：

```powershell
python start.py --run candidate_discover -- `
  --checkout E:\path\to\Vibe-Trading
```

发现器使用 AST 读取 `__alpha_meta__` 字面量，要求 checkout 的 origin
与登记仓库一致、HEAD 等于固定 commit 且工作区完全干净，并核对许可证
blob和每个因子文件的 Git blob；它不会导入或执行上游模块。选择少量
因子时可以同时生成不可执行的导入草案：

```powershell
python start.py --run candidate_discover -- `
  --checkout E:\path\to\Vibe-Trading `
  --select academic_high52w `
  --select academic_illiq
```

其他已登记仓库不必模仿 Vibe 的目录结构。先人工阅读固定 commit 中的因子
文件，填写 YAML 审查清单，再传入 `--manifest`：

```powershell
python start.py --run candidate_discover -- `
  --source-id example_source `
  --checkout E:\path\to\fixed-checkout `
  --manifest path\to\factor_review_manifest.yaml `
  --select upstream_factor_id
```

清单 schema v1 要写明 `source_id`、固定 `source_commit`、审查人、
带时区的审查时间、审查理由，以及每个因子的上游 ID、相对文件路径、精确
Git blob、公式、所需列、频率和预热期。发现器会逐项核对，但不会运行上游
Python 代码。不同来源生成的候选 ID 会自动带来源前缀，避免同名冲突。

草案状态为 `imported`，`adapter: null`、`direction: unreviewed`，不能进入
Candidate Zoo。必须人工补齐来源审查、经济假设、方向、参数、PIT契约、
本地适配器和公式一致性测试，再升级为可计算版本。

发现命令生成的草案会绑定完整 `discovery_inventory_hash`。先生成只读导入
计划：

```powershell
python start.py --run candidate_import
```

它会重新验证发现清单哈希、重新生成草案并逐字段比较，同时拒绝来源 commit
变化、重复 factor ID、重复输出列和重复上游身份。默认不修改目录；确认后
显式追加 `--apply` 才把条目合并进外部候选目录：

```powershell
python start.py --run candidate_import -- --apply
```

这里的“导入”只表示进入隔离候选区。命令强制新条目保持 `imported`、
`adapter: null`、`allowed_in_strategy: false`，并检查导入前后的可计算候选集合
完全相同。因此导入后仍不能运行 Candidate Zoo、Validation 或 Bench；必须
完成上述人工复核、本地适配和激活证据流程。

主来源和二级归属都可以用固定 Git checkout 做机器审计。例如：

```powershell
python start.py --run candidate_provenance_audit -- `
  --attribution-checkout `
  "corrcalc-graphs-pipeline=E:\path\to\corrcalc-graphs-pipeline"
```

该命令要求 origin、HEAD、工作区清洁度、许可证 blob 和证据文件 blob 全部
与目录一致，只写 provenance 报告，不执行上游代码，也不修改策略。
provenance 和性能报告都使用统一不可变写入：同一 `evidence_hash` 可以
幂等复用原文件，不同哈希必须指定新路径，不能静默覆盖已有证据。

本地适配器还必须通过独立冻结期望值夹具。CSV 至少包含 `date`、`code`、
目录声明的所有输入列和 `expected_value`；期望值应由人工按固定上游公式
独立计算或复核，不能用待测适配器自己生成：

```powershell
python start.py --run candidate_formula_verify -- `
  --factor-ref your_imported_factor@0.1.0 `
  --fixture path\to\reviewed_formula_fixture.csv `
  --output path\to\immutable_formula_report.json
```

公式验证逐行比较 date/code 权威矩阵、有限数值、NaN 和正负无穷语义，
并用打乱输入后的重复计算检查确定性。报告固定夹具、期望输出、实际输出、
适配器、参数、候选定义和上游文件 blob；不执行任何上游代码。

拟适配器尚未绑定时，也可以先在真实 PIT 行情上跑通用性能预算：

```powershell
python start.py --run candidate_adapter_benchmark -- `
  --factor-ref your_imported_factor@0.1.0 `
  --max-seconds 10 `
  --output path\to\candidate_performance.json
```

该命令直接使用目录中白名单化的 `proposed_adapter` 和冻结参数，只生成
行数、有效值、上下文/输出哈希与耗时证据；它不会把适配器绑定进目录。

当 imported 候选已经完成技术工作后，可生成只读激活准备报告：

```powershell
python start.py --run candidate_activation_ready -- `
  --factor-ref your_imported_factor@0.1.0 `
  --pending-hypotheses path\to\that_factor_pending_hypotheses.yaml `
  --provenance-report path\to\immutable_provenance.json `
  --formula-report path\to\immutable_formula_report.json `
  --performance-report path\to\immutable_performance.json
```

readiness 会重新计算三份报告的 `evidence_hash`，并核对来源/许可证/NOTICE、
当前与拟升级因子身份、白名单适配器、完整参数、PIT 上下文哈希、输出哈希、
公式夹具/期望/实际输出、NaN/无穷语义、输入及成员行数、性能预算和实际
耗时的一致性。只修改 `passed`、更换 `adapter`、伪造行数或让耗时超过
预算，都会产生阻断项，不能进入人工批准。

它核对主/二级来源、性能报告、冻结参数、拟绑定适配器/版本和 pending
假设，并把唯一匹配的 `hypothesis_id@version` 及完整定义 SHA-256 写进
readiness。即使全部通过，报告仍固定写入
`activation_authorized=false`，必须等待用户明确批准后才能修改目录绑定。
旧版、未携带这两个假设身份字段的 readiness 只能作为历史记录，不能用于
新的批准。

批准或拒绝要另存为与 readiness 哈希绑定的人工决定，例如：

```powershell
python start.py --run candidate_activation_decide -- `
  --readiness path\to\factor__version.readiness.json `
  --decision approve --decided-by workspace_user `
  --rationale "批准隔离升级并运行候选 Bench。"
```

readiness 默认按 `factor_ref` 写成
`FACTOR__VERSION.readiness.json`：同哈希可幂等复用，不同哈希不能覆盖。
人工决定也默认按同一因子命名，但属于一次性证据；目标文件一旦存在，即使
内容相同也拒绝再次写入。命令要求明确传入 readiness，避免误用另一个候选或
旧版通用文件。它只记录权限边界，不会自行修改目录或正式策略。

记录批准后，先生成机器校验的激活计划：

```powershell
python start.py --run candidate_activate -- `
  --pending-hypotheses path\to\that_factor_pending_hypotheses.yaml `
  --readiness path\to\activation_readiness.json `
  --decision path\to\activation_decision.json
```

默认行为只写计划，不修改配置。计划会逐项核对：批准记录是否绑定同一份
readiness、候选定义和参数是否发生变化、拟绑定版本和适配器是否一致、pending
假设是否唯一、其版本和定义哈希是否仍与 readiness 完全一致、活动假设是否
重复。因此，哪怕批准后把 pending 假设换成“绑定同一因子的新版本或新内容”，
激活也会被拦截。确认计划后，使用完全相同的参数并显式追加 `--apply`
才会同时更新候选目录和假设登记：

```powershell
python start.py --run candidate_activate -- `
  --pending-hypotheses path\to\that_factor_pending_hypotheses.yaml `
  --readiness path\to\activation_readiness.json `
  --decision path\to\activation_decision.json `
  --apply
```

写入前会用真实目录/假设加载器验证临时文件，并检查原配置没有并发变化；
多文件写入中途失败会恢复原字节。最后一个 pending 假设迁走后，专用 pending
文件会被移除。整个事务记录 `strategy.yaml` 的前后 SHA-256，且不授权修改它。

Qlib158 第二批审查发现 Vibe 文件头的 Apache-2.0 声明与其固定 Qlib
commit 根许可证（MIT）不一致，因此相关条目仍被阻断。固定文件、blob 和
处置记录见 `research/config/notices/vibe_trading_qlib158_review.md`。

Microsoft Qlib 已从干净固定 checkout 登记为第二来源。固定 commit 为
`d5379c520f66a39953bad76234a7019a72796fd0`，MIT LICENSE blob 为
`9e841e7a26e4eb057b24511e7b92d42b257a80e5`，真正定义公式的
`qlib/contrib/data/loader.py` blob 为
`4d11f3a34cc1d12728723956c8e9324556eee8e3`。来源登记计划证据哈希为
`bd7860e6f5ee6b87bacb05edec5821ede242479b434ac563e796b033deb59c6d`。

用户只批准 KMID2、RSV20 进入本地适配；VSTD20、WVMA20 未获选择、没有
导入。两因子 finalization 证据哈希为
`326100b4e408b61cb8f4a6e52b3bd10ac993493384dd5aafb7dfc831775cd793`，
导入计划证据哈希为
`bc47676aac70259e40332fe4b9a1c36eea00c9352df1f2a4b9c7a7cfc8e1b455`。
两者随后分别通过独立公式夹具、来源、性能、假设、readiness 和人工决定，
激活为隔离的 `computable 1.0.0`，始终保持
`allowed_in_strategy: false`。KMID2 与 RSV20 公式证据哈希分别为
`416f04ffca76b3a5057eaedac9dc8cce9c47670256d642e02cd670fddfa109fd`
和
`2fd06a4ff686e20cf2fab9d3baaaa0a2da242c66c34e73e24b7b27a69c3bcbc7`；
真实行情性能分别为 0.416 秒和 0.739 秒，均通过 10 秒预算。旧 v2 四公式
pending 包继续作为历史快照保留。

Academic 第二批在首轮可信 Candidate Bench 后加入
`external_academic_retskew@1.0.0`：它独立实现固定上游的“过去60日简单
收益样本偏度取负，再做逐日截面 z-score”，仍是隔离候选。
`academic_carhart_mom` 的实现与其“经典跳过最近一月动量”标签在数学上
不等价，仍需先明确是复刻上游代理公式，还是另建经典公式定义。固定 blob
与阻断理由见 `research/config/notices/vibe_trading_academic_review.md`。

### 首轮可信 Bench 结果（2026-08-01）

首批三个候选均未准入，且没有修改任何正式策略：

- 52周高点 OOS Rank IC 为 0.0260，但 IC IR 仅 0.0895，Walk-Forward
  只有1折，后续状态为 `decayed_candidate`；
- 非流动性代理 OOS Rank IC 为 -0.0096，随机对照和方向门禁均未通过；
- 21日短期反转 OOS Rank IC 为 0.0148、IC IR 为 0.0653，低于冻结门槛，
  但衰退状态为 `healthy`；
- 三者之间均判定为 `distinct`，失败不是由重复性造成；
- 2024 固定 OOS 在5日标签隔离后只有237个有效 IC 日，低于预设240日，
  因此报告同时如实保留 `insufficient_data`。没有事后降低门槛。

权威证据位于
`research/reports/candidates/bench/run_cards/20260801T130500Z-candidate_bench-507742667835/`。

### 第二批 retskew Bench 结果（2026-08-01）

`external_academic_retskew@1.0.0` 的 OOS Rank IC 为 0.0313，随机对照通过，
3 个 Walk-Forward 折均为正；与另外三只候选的配对审查也均为
`distinct`。但其 IC IR 为 0.2224，仍低于冻结门槛 0.30，衰退状态为
`watch`，同时仍受237个有效 OOS 日不足的门禁约束。因此它与原三只一同
保持隔离，目录生命周期记录为 `admission_evaluated`，不允许进入正式策略。

本轮权威证据位于
`research/reports/candidates/bench/run_cards/20260801T131621Z-candidate_bench-2a073ec1315f/`。

### 第三批 BAB Bench 结果（2026-08-01）

`external_academic_bab@1.0.0` 已完成本地公式适配、PIT 上下文、确定性、
时间安全、缺失值、性能与回归测试。完整计算使用 1,547,603 行历史行情；
逐日成分上下文覆盖 1,592 个交易日、795,988 个成员记录，成员与行情缺失
配对为 0。市场收益和横截面标准化只使用同日真实中证500成分股。

BAB 的 2024 固定样本外 Rank IC 为 0.0457，随机对照调整后 p 值为 0.01，
并且与另外四只候选均判定为 `distinct`。但 IC IR 只有 0.1384，低于冻结
门槛 0.30；252日预热后只能形成1个 Walk-Forward 折，且后续衰退状态为
`decayed_candidate`。因此未准入，生命周期记录为 `admission_evaluated`，
正式策略保持不变。

权威证据位于
`research/reports/candidates/bench/run_cards/20260801T135427Z-candidate_bench-79a6ec76d251/`。
若要公平满足“2年训练 + 至少3个半年滚动折”，下一步应补充约2019年或
更早开始、来源可核验的 PIT 中证500成分和对应行情，而不是降低现有门槛。

### 第四批 PIT 统一与成交量代理 Bench（2026-08-01）

审查发现，旧版 high52w、illiq、strev 和 retskew 虽然最终评测只保留
同日成员，但横截面 z-score 曾使用历史成分并集。为了避免指数外股票改变
当日均值和标准差，四个定义升级为 `1.1.0`；旧 `1.0.0` Run Card 只保留
为历史证据，不能被新版继承。

同批加入 `external_vibe_inverse_volume_growth@1.0.0`。它忠实复刻固定
`academic_cma` 文件的实际量价公式：`60日平均成交量 → log(x+1) → 与60日
前做差 → 取负 → 同日PIT截面z-score`。本地名称明确称为成交量增长反转
代理，不称作经典 Fama-French CMA。

六候选新版 Bench 的 Run ID 为
`20260801T141358Z-candidate_bench-4a0b00ce08ad`。新成交量候选的 OOS Rank
IC 为 0.0292、IC IR 为 0.2305、随机对照调整后 p 值为 0.012，后续状态
为 `healthy`；与其余五个候选均为 `distinct`。但它只有2个 Walk-Forward
折，IC IR 低于0.30，且固定 OOS 仍只有237个有效日，因此没有准入。
六个候选全部保持 `admission_evaluated`，正式策略未修改。

权威证据位于
`research/reports/candidates/bench/run_cards/20260801T141358Z-candidate_bench-4a0b00ce08ad/`。

### 第五批 corr_rewire 七候选 Bench（2026-08-01）

用户批准记录已与技术 readiness 哈希绑定，决策证据哈希为
`32136fb0ae35a2c5e5d9bb555d1886ecfffd2018c712e0ad8dbc62cf48b9f3c7`。
`external_vibe_corr_rewire_stability@1.0.0` 随后绑定
`academic_corr_rewire`，进入隔离 Candidate Zoo，并与原六个候选共同运行
完整 validation、无标签 screen 和 Alpha Bench。

新候选在2024固定 OOS 的 Rank IC 为 -0.00464、IC IR 为 -0.0449，随机
对照调整后 p 值为1.0；2个 Walk-Forward 折的正向比例为0，中位折 IC 为
-0.0166。它与其余六个候选全部判定为 `distinct`，说明失败不是因为重复，
而是当前冻结定义和方向没有显示收益预测力。其基线均值非正，因此衰减报告
只能标记为 `insufficient_data`。七个候选均未准入，生命周期统一记录为
`admission_evaluated`，正式策略保持不变，门槛未被事后降低。

修正“候选拒绝不等于流程故障”的批次语义后，使用完全相同的数据和门槛
复跑，统计结果不变。随后目录升级到 schema v4，把 Vibe NOTICE 的 SHA-256
也纳入来源身份，再次按原门槛复跑。当时的七候选 Run ID 为
`20260801T162808Z-candidate_bench-51039ed6d8a2`，Run Card 状态为
`succeeded`，并明确记录“准入0个、未准入7个”。权威证据位于
`research/reports/candidates/bench/run_cards/20260801T162808Z-candidate_bench-51039ed6d8a2/`。

### 第六批长期反转八候选 Bench（2026-08-02）

固定 Vibe 文件 `academic_hml` 的实际表达式是负252日价格收益，不是经典
账面市值比 HML。它已用诚实名称
`external_vibe_long_term_reversal@1.0.0` 激活为隔离 computable 候选。
用户批准记录绑定 readiness，决策证据哈希为
`4bf12772d0b5c08200962c7aabb878258a8489268a38fbaf645ef31f20e9f134`；
激活计划证据哈希为
`5b11e7c309f0f334c735a5d2e4996ba60e258173322e1e5b3440b337ac390a98`。

独立公式、缺失值、PIT、确定性、因果性和性能测试已经通过。通用性能门禁
在1,547,603行真实行情上耗时0.432秒，通过10秒预算，证据哈希为
`02573330c43cfaf5f09861056c75a7643f8e3391266f181fc34b34ea1dff9b28`。
固定来源审计哈希为
`49558c4b4e47a7af2ecc3c948e3eaf152390c062139f2508e3016c3aa7a236b8`。
待检验假设已单独登记，技术 readiness 无问题，证据哈希为
`9e27e13b62df32f2298ee0b5caf369a54544c3595ccd82deb20f755d7a023227`；
批准后通过原子事务迁入活动假设登记。

八候选 Bench Run ID 为
`20260801T170819Z-candidate_bench-7c9abd98b978`，状态 `succeeded`，
冻结24项制品，统计准入0个、未准入8个。长期反转代理通过无标签预筛：
1,340个有效日、预热后覆盖率0.9963、平均秩换手0.0208。2024固定 OOS
Rank IC 为 -0.02716、IC IR 为 -0.10025、调整后随机对照 p 值为1.0；
仅有1个 Walk-Forward 折，最终状态 `insufficient_data`。它与其余七个
候选的重复性分类全部为 `distinct`，失败不是因为同因子重复。由于基线
均值为负，衰退状态也只能是 `insufficient_data`。生命周期已显式对账到
`admission_evaluated`，没有产生 promoted，正式策略保持不变。

当前权威证据位于
`research/reports/candidates/bench/run_cards/20260801T170819Z-candidate_bench-7c9abd98b978/`。

### 第七批 Qlib 十候选 Bench（2026-08-09）

KMID2、RSV20 分别通过独立激活事务进入隔离 Candidate Zoo。KMID2 人工
决定证据哈希为
`045c4430c67ee664bbbb7783094c82eb1f81aa3b20749ec26615199548dd55ae`，
RSV20 为
`2565cbf5f02821939943c249cd4bfcd27931671f4e1b7320b6e7171da287dbbf`。

十候选 Bench Run ID 为
`20260809T065921Z-candidate_bench-cb8de9146270`，状态 `succeeded`，
准入 0 个、未准入 10 个：

- KMID2 无标签预筛通过，有效日 1,592、覆盖率 1.0、平均秩换手
  0.3358；固定 OOS Rank IC 为 0.01407、IC IR 为 0.07592，调整后随机
  对照 p 值为 0.02；3 个 Walk-Forward 折仅 1/3 为正，中位折 IC 为
  -0.02132，因此为 `insufficient_data`；
- RSV20 无标签预筛通过，有效日 1,573、覆盖率 0.99998、平均秩换手
  0.1113；固定 OOS Rank IC 为 -0.00608、IC IR 为 -0.03089，调整后
  p 值为 1.0；3 折正向比例为 0，中位折 IC 为 -0.01170，因此为
  `insufficient_data`；
- 两项新因子与其余候选的重复性分类均为 `distinct`。RSV20 与 52 周高点
  的平均秩相关约 0.3196，没有达到 0.80 重复门槛；
- KMID2 的衰退状态为 `decayed_candidate`，但不会自动退役；RSV20 因
  基线均值非正而为 `insufficient_data`；
- 生命周期已对账为 `admission_evaluated`，没有产生 promoted，正式策略
  保持不变。

权威证据位于
`research/reports/candidates/bench/run_cards/20260809T065921Z-candidate_bench-cb8de9146270/`。

### 剩余 academic 来源预审

固定 commit 上其余 academic 文件已经逐一核对，但没有批量导入：

- `academic_corr_rewire` 已完成来源、性能、假设、激活和七候选 Bench；
- HML 已按上面的诚实长期反转名称完成激活和八候选 Bench，但未准入；
- MKT_RF、RMW、SMB 仍未注册：它们是量价代理，不是文件名所指的经典
  市场、盈利或规模因子，并且与现有动量、低波、流动性候选重叠。

详细公式、固定 blob 和处置理由见
`research/config/notices/vibe_trading_academic_remaining_review.md`。这些条目
除 corr_rewire 和上述 imported 长期反转代理外，其余条目保持未注册，
避免把“因子数量多”误当成“因子库质量高”。

其中 `academic_corr_rewire` 的二级 Apache-2.0 来源已固定并通过真实
checkout 审计，已用诚实名称激活为
`external_vibe_corr_rewire_stability@1.0.0`。精确滚动实现、缺失值回退、
PIT、确定性和时间安全测试现已完成；500股×320日性能回归约1.18秒，完整
1,547,603行真实数据运行8.274秒，通过30秒预算，证据哈希为
`ee953adb71c94698aa041201138350fbb5999df0c3d8d6f4f92568b0ebaa18d3`。
收益假设也已在任何 Bench 前登记。

当前主来源与二级来源组合审计哈希为 `a6a5b801733dbe0a038e391eca7b98ae2c4bf14d6ea6355df6566340363adba9`；
computable 技术 readiness 已通过且无技术问题，证据哈希为
`0409b415516365acd9ba9dfbff3aaba58459c6a82f9d57acd3aa631baccdd32e`，
随后用户批准并完成七候选 Bench；结果见上面的第五批记录。

## 本地校验

```powershell
python research/pipeline/run_candidate_validation.py
```

也可以只校验一个版本化候选：

```powershell
python research/pipeline/run_candidate_validation.py `
  --factor-ref external_academic_strev@1.1.0
```

校验内容包括：

- AlphaZoo输入输出矩阵合同；
- 公式口径回归；
- 输入乱序确定性；
- 修改未来数据不影响过去结果的时间安全哨兵；
- NaN预热期与覆盖率；
- `+/-inf` 拒绝；
- 参数、目录和数据指纹；
- 计算耗时记录；
- 100只股票 × 320个交易日的向量化性能回归预算。

产物写入：

```text
research/reports/candidates/validation/
├── candidate_inventory.csv
├── candidate_validation_report.json
└── candidate_values.csv
```

报告的 `evidence_hash` 排除机器相关的运行耗时，相同目录、数据和结果应
产生同一哈希。校验只把候选证明为本地可计算且因果安全，不构成 Alpha
Bench 准入，更不会自动晋升。

## 候选预筛与准入

先审计研究缓存是否真的具备逐行来源和已绑定的 coverage 清单：

```powershell
python start.py --run candidate_data_audit
```

审计器只读取缓存并写出 `candidate_cache_audit.json`，不会根据目录名或
配置猜测 `price_source` 或 `status_source`。旧缓存缺少逐行价格来源或
ST/停牌状态来源时只允许用于本地 Adapter
校验/无标签预筛。正式 Bench 先逐交易日构建历史成分证据，再通过正式
抓取入口建立新的独立缓存：

```powershell
python start.py --run fetch_membership
python start.py --run fetch_research -- --force
```

成分脚本不在相邻查询日之间推断成员，只在完整覆盖请求交易日后生成
面板收据。正式抓取先核对面板与收据哈希，再把 manifest 绑定到实际
`prices_pit.parquet`、成分面板及其 SHA-256、大小、行数、列、日期范围和
来源计数。缓存被替换、来源未声明或清单仍处于 `requested` 状态时，
Candidate Bench 一律拒绝。

无收益标签预筛只检查覆盖、有效截面、离散度、秩换手和候选间重叠：

```powershell
python start.py --run candidate_screen
```

完整可信候选流程使用：

```powershell
python start.py --run candidate_bench
```

它依次执行本地校验、无标签预筛、候选假设精确绑定、固定 OOS Alpha
Bench、因子间重复性审查和衰退监控。候选未达到准入线是正常研究结论，
不会再把完整运行误记为故障；只有数据、PIT、校验或证据链损坏才返回失败。
单个候选是否准入仍由自己的冻结 `state` 决定，不能借用整批成功状态。
纯量价候选不宣称做了行业暴露审查：
报告明确记录 `industry_review_mode=disabled`，行业明细为空，仅使用相关性
与残差增量 IC 判断候选是否重复。coverage/PIT 或证据无效时会先冻结已生成
证据再失败。候选即使统计准入，也保持 `candidate`，不会自动修改正式策略。

Bench 完成后，用冻结证据对账目录生命周期：

```powershell
python start.py --run candidate_lifecycle
```

默认只生成
`research/reports/candidates/lifecycle/lifecycle_reconciliation.json`，逐个核对
Run ID、版本、参数哈希、AlphaZoo 研究身份、七类冻结制品和正式策略哈希。
只有证据全部一致时，显式追加 `--apply` 才把参与 Bench 的候选推进到
`admission_evaluated`。该命令的最高目标状态被固定为
`admission_evaluated`，代码和测试都禁止它产生 `promoted`；如果目录已经
一致，则不会为了格式化而重写 YAML。未进入 Candidate Zoo 的 imported
草案不会污染历史 Bench；但参与过 Bench 的因子或其依赖来源发生公式、
版本、参数、适配器、上游 blob 等漂移时仍会立即阻断。

滚动因子的时间顺序是“历史成分并集的完整过去行情计算 → 同一信号日只在
PIT 成分内做横截面变换 → 同一 PIT 成分矩阵筛选评测”。因此新调入指数的
股票可以使用调入前已经公开的价格历史，不会被误当作刚上市；指数外股票
又不能改变当日 z-score 或进入评测。完整计算矩阵与最终合格矩阵分别写入
Run Card，并由 membership 证据哈希绑定。

## 人工晋升证据与决策

只有 Candidate Bench 完整执行、冻结证据并完成上述生命周期对账后，才可
进入晋升复核。随后仅生成证据评估：

```powershell
python start.py --run candidate_promote -- `
  --factor-ref external_academic_strev@1.1.0
```

门禁会重新核对当前目录和参数、成功 Run Card 及其冻结产物、Alpha
Bench `admitted`、已登记且得到支持的假设、重复性审查、健康的衰退
状态，以及 `config/strategy.yaml` 自 Bench 后没有变化。任何文件漂移、
无效证据、重复候选或生命周期未就绪都会写成阻断项。

只有用户已经人工复核并明确决定时，才记录决定：

```powershell
python start.py --run candidate_promote -- `
  --factor-ref external_academic_strev@1.1.0 `
  --decision approve `
  --decided-by "your-name" `
  --rationale "人工复核结论"
```

即使 `approve` 成功，也只生成带证据哈希的决策 JSON，仍不会修改正式
策略。之后必须单独人工修改 Strategy Specification，并重新运行正式研究、
回测、风险与组合偏差审计。`reject` 则记录继续保留为外部候选。

证据与决策文件名同时包含 `factor_ref` 和冻结的 Candidate Bench run ID。
相同证据可以幂等复核，但内容不同的证据不能覆盖旧文件；同一因子、同一
Bench run 的人工决定一经写入就不可覆盖。写决定前还会重新计算
`evidence_sha256`，因此修改过 `eligible`、阻断项或任何检查内容的证据
不能被签字。若需要重新决定，必须产生新的可信 Bench run 和新证据链。

候选政策和回溯性假设分别位于：

```text
research/config/candidate_factors.yaml
research/config/external_hypotheses.yaml
```
