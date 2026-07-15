# 项目结构

```
aaalianghua/
├── quant/                 # 共享核心包（数据、策略、回测引擎、features）
├── research/              # 【回测研究】独立子项目
│   ├── config/            # experiment.yaml（日线）/ experiment_intraday.yaml（日内）
│   ├── intraday/          # 日内读数、股票池、策略工厂（仅 research）
│   ├── pipeline/          # 研究 / 日线回测 / 日内回测 / 仿真审计
│   ├── scripts/           # fetch_historical.py
│   ├── reports/           # 研究/回测报告
│   └── start.py           # 子项目启动器
├── final work/            # 【日常运维】盘前/仿真/监控
│   ├── config/            # experiment.yaml（hold_review + data/prices）
│   └── reports/           # daily / paper / monitor / ops
├── scripts/               # 日常运维 CLI（morning、monitor、eod…）
├── config/                # 根目录拉数配置（data.yaml → data/prices）
└── data/
    ├── prices/            # 日常增量日线
    └── prices_baostock/   # 回测 5 分钟缓存
```

## 职责边界

| | research | ops（final work + scripts） |
|--|----------|----------------------------|
| 目标 | 策略验证、历史回测 | 盘前决策、仿真成交、监控 |
| 数据 | `data/prices_baostock` | `data/prices` |
| 配置 | `experiment.yaml` + `experiment_intraday.yaml` | `final work/config/experiment.yaml` |
| 调仓 | 日线 `full` / 日内 bar 级 | `hold_review` |
| 启动 | `research/start.py` / `run_intraday_backtest.py` | `start.py --run morning` |

## 共享层

`quant` 包被两侧共用：策略类、回测引擎、数据契约、portfolio 构建逻辑。

配置通过 `load_experiment(profile="ops"|"research")` 区分，避免互相覆盖。
