"""根据 experiment.yaml 构造策略实例。"""
from __future__ import annotations

from quant.common.config import PROFILE_OPS, load_experiment
from quant.strategies import MultiFactorStrategy, MomentumFilterStrategy

_REBALANCE_FREQ = {
    "daily": "D",
    "weekly": "W",
    "monthly": "M",
    "d": "D",
    "w": "W",
    "m": "M",
}


def make_strategy(profile: str = PROFILE_OPS):
    s = load_experiment(profile)["strategy"]
    if s.get("name", "multi_factor") == "momentum":
        return MomentumFilterStrategy(n_holdings=int(s.get("n_holdings", 40)))
    freq = _REBALANCE_FREQ.get(str(s.get("rebalance_freq", "monthly")).lower(), "M")
    return MultiFactorStrategy(
        n_holdings=int(s.get("n_holdings", 40)),
        factor_weights=s.get("factor_weights"),
        value_financial_weights=s.get("value_financial_weights"),
        rebalance_freq=freq,
    )


def generate_strategy_scores(
    strategy,
    prices,
    *,
    strategy_cfg: dict | None = None,
    profile: str = PROFILE_OPS,
):
    """持有审查模式用每日得分；全量调仓模式用策略默认信号日。"""
    cfg = strategy_cfg or load_experiment(profile).get("strategy", {})
    mode = str(cfg.get("rebalance_mode", "full")).lower()
    if mode == "hold_review" and hasattr(strategy, "generate_daily_scores"):
        return strategy.generate_daily_scores(prices)
    return strategy.generate_signals(prices)
