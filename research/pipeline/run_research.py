"""因子研究编排：IC、分组收益、研究报告。

运行：python research/pipeline/run_research.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from _common import (
    RESEARCH_ROOT,
    build_tradable_universe,
    ensure_report_dir,
    load_experiment,
    load_prices,
    make_strategy,
)


def forward_returns(prices: pd.DataFrame, days: int) -> pd.DataFrame:
    df = prices.sort_values(["code", "date"]).copy()
    df["forward_return"] = df.groupby("code")["close"].pct_change(days).shift(-days)
    return df[["date", "code", "forward_return"]].dropna()


def quantile_portfolio_returns(
    signals: pd.DataFrame,
    fwd: pd.DataFrame,
    *,
    n_quantiles: int = 5,
    score_col: str = "score",
) -> pd.DataFrame:
    merged = signals.merge(fwd, on=["date", "code"], how="inner")
    rows = []
    for dt, g in merged.groupby("date"):
        g = g.dropna(subset=[score_col, "forward_return"])
        if len(g) < n_quantiles * 5:
            continue
        g = g.copy()
        g["quantile"] = pd.qcut(g[score_col], n_quantiles, labels=False, duplicates="drop")
        for q, sub in g.groupby("quantile"):
            rows.append(
                {
                    "date": dt,
                    "quantile": int(q) + 1,
                    "mean_return": sub["forward_return"].mean(),
                }
            )
    daily = pd.DataFrame(rows)
    if daily.empty:
        return daily
    pivot = daily.pivot(index="date", columns="quantile", values="mean_return")
    return pivot.cumsum().add(1.0)


def main() -> None:
    exp = load_experiment()
    r_cfg = exp.get("research", {})
    n_q = int(r_cfg.get("n_quantiles", 5))
    fwd_days = int(r_cfg.get("forward_days", 5))

    print("[1/4] 加载并清洗数据 ...")
    prices = load_prices()
    prices = build_tradable_universe(prices)
    print(
        f"      {prices['date'].min()} ~ {prices['date'].max()}, "
        f"{prices['code'].nunique()} 只股票"
    )

    print("[2/4] 生成策略信号 ...")
    strat = make_strategy()
    from _common import normalize_signals

    signals = normalize_signals(strat.generate_signals(prices))
    score_col = "score"

    print("[3/4] 计算 IC 与分组收益 ...")
    from quant.metrics import compute_ic

    fwd = forward_returns(prices, fwd_days)
    factor_df = signals[["date", "code", "score"]].rename(columns={"score": "factor"})
    ic_series = compute_ic(
        factor_df,
        fwd,
        factor_col="factor",
        return_col="forward_return",
    )
    ic_summary = pd.Series(
        {
            "ic_mean": ic_series.mean(),
            "ic_std": ic_series.std(),
            "ic_ir": ic_series.mean() / ic_series.std() if ic_series.std() else 0.0,
            "n_days": len(ic_series),
        },
        name=strat.__class__.__name__,
    )
    q_nav = quantile_portfolio_returns(signals, fwd, n_quantiles=n_q)

    print("[4/4] 写入报告 ...")
    name = exp["strategy"].get("name", "strategy")
    out = ensure_report_dir("research", name)
    ic_series.to_csv(out / "ic_series.csv", header=True)
    ic_summary.to_csv(out / "ic_summary.csv", header=True)
    if not q_nav.empty:
        q_nav.to_csv(out / "quantile_returns.csv")

    lines = [
        f"# 研究报告: {name}",
        "",
        "## IC 摘要",
        "",
        f"- IC 均值: {ic_summary['ic_mean']:.4f}",
        f"- IC 标准差: {ic_summary['ic_std']:.4f}",
        f"- IC IR: {ic_summary['ic_ir']:.4f}",
        f"- 有效交易日: {int(ic_summary['n_days'])}",
        "",
        "## 配置",
        "",
        f"- 前瞻收益天数: {fwd_days}",
        f"- 分组数: {n_q}",
        f"- 配置文件: `{RESEARCH_ROOT / 'config'}`",
        "",
    ]
    (out / "research_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n研究产出: {out}")
    print(ic_summary)


if __name__ == "__main__":
    main()
