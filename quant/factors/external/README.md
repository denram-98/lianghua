# External candidate factors

本包承载与正式 Alpha Zoo 隔离的外部候选因子：

- `catalog.py`：来源、许可证 blob、二级归属、版本、参数与生命周期目录；
- `discovery.py`：校验 origin、干净 checkout 与固定 Git commit；Vibe 使用 AST，其他来源可使用绑定文件 blob 的人工审查清单；随后把哈希绑定草案显式导入为不可执行候选；
- `adapters.py`：经过本地复核的显式白名单实现；
- `formula_verification.py`：用人工复核的冻结 CSV 期望值检查公式数值、
  NaN/无穷语义、权威矩阵和确定性，并生成不可变证据；
- `evidence.py`：统一验证 `evidence_hash`；同哈希幂等复用，不同证据
  禁止覆盖；
- `validation.py`：接口、确定性、时间安全与覆盖率校验；
- `screening.py`：不使用收益标签的信号健康预筛。
- `activation.py`：把 readiness、人工批准、目录和 pending 假设绑定成显式激活事务；
- `research/pipeline/benchmark_candidate_adapter.py`：在真实 PIT 行情上评估已绑定或拟绑定适配器，支持 imported 候选且不执行激活；
- `source_onboarding.py`：先从干净 checkout 生成默认未批准的审查包，再固定新来源 commit、许可证、NOTICE 哈希和人工审查；两步都不导入因子；
- `lifecycle.py`：用冻结 Candidate Bench 证据对账工程生命周期，最高只到 `admission_evaluated`；
- `promotion.py`：评估正式晋升证据并记录人工决定，不直接修改策略。

完整流程和安全边界见
[`docs/external_candidate_factors.md`](../../../docs/external_candidate_factors.md)。
此包不会修改 `config/strategy.yaml`，也不会自动晋升候选。
目录 schema v4 对主来源和二级代码来源都使用固定 commit/blob，并固定
本地 NOTICE 的 SHA-256；许可证
声明存在冲突的因子不得进入 `computable`。
