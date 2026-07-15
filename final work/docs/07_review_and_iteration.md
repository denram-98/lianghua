# 07 复盘与迭代

## 1. 复盘节奏

| 频率 | 模板 | 内容 |
| --- | --- | --- |
| 每日 | — | 交易执行、偏差、告警 |
| 每周 | `templates/report_template.md` | 收益、换手、因子 IC |
| 每月 | `templates/postmortem_template.md` | 深度复盘、策略治理 |
| 异常事件 | `templates/postmortem_template.md` | 根因、改进项 |

## 2. 迭代准入

新因子 / 新参数上线前：

1. 研究期 IC 达标（见 `03_research_pipeline.md`）
2. 回测 + `checklist.py` 全绿
3. 仿真盘 ≥ 8 周（`config/experiment.yaml` → `paper.min_weeks`）
4. 书面评审（策略委员会或自我 checklist）

## 3. 策略退役条件

- 连续 6 个月样本外 Sharpe < 0
- 成本翻倍后年化收益 < 0 且持续 3 月
- 因子 IC 连续 12 周 IR < 0.1

## 4. 仿真盘记录

`run_paper.py` 每次运行追加一行到 `reports/paper/journal.csv`：

- 日期、策略名、模拟净值、备注

## 5. 与主仓库文档

- 月度复盘：[`docs/monthly_review.md`](../../docs/monthly_review.md)
- 陷阱清单：[`docs/pitfalls_checklist.md`](../../docs/pitfalls_checklist.md)

## 6. 验收

- [ ] 至少完成 1 次周报（使用模板）
- [ ] `reports/paper/journal.csv` 有记录
