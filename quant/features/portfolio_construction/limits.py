"""成本模型与持仓约束（统一读取 final work/config）。"""
from __future__ import annotations

from quant.backtest import CostModel
from quant.common.config import PROFILE_OPS, load_profile_yaml
from quant.risk import RiskLimits


def make_cost_model(*, stress: bool = False, profile: str = PROFILE_OPS) -> CostModel:
    c = load_profile_yaml("costs.yaml", profile)
    mult = float(c.get("stress_multiplier", 2.0)) if stress else 1.0
    return CostModel(
        commission=float(c["commission"]) * mult,
        stamp_tax=float(c["stamp_tax"]) * mult,
        slippage_bps=float(c["slippage_bps"]) * mult,
    )


def make_risk_limits(profile: str = PROFILE_OPS) -> RiskLimits:
    r = load_profile_yaml("risk_limits.yaml", profile)
    return RiskLimits(
        max_single_weight=float(r.get("max_single_weight", 0.05)),
        max_industry_weight=float(r.get("max_industry_weight", 0.25)),
        min_holdings=int(r.get("min_holdings", 20)),
        gross_leverage=float(r.get("gross_leverage", 1.0)),
    )
