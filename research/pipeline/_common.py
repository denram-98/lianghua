"""research 编排层公共工具（profile=research）。"""
from __future__ import annotations

import sys
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import pandas as pd

RESEARCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = RESEARCH_ROOT.parent
CONFIG_DIR = RESEARCH_ROOT / "config"
REPORTS_DIR = RESEARCH_ROOT / "reports"
PROFILE = "research"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from quant.common.config import load_experiment as _load_experiment
from quant.common.config import load_profile_yaml as load_yaml
from quant.data.coverage import (
    assess_configured_price_coverage,
    coverage_manifest_path,
    load_coverage_manifest,
)
from quant.research import ResearchRunCard
from quant.features.data_ingestion import (
    build_tradable_universe as _build_tradable_universe,
    load_prices_from_experiment,
    precheck_data,
)
from quant.features.ops_orchestration.reports import ensure_report_dir as _ensure_report_dir
from quant.features.portfolio_construction import (
    build_target_weights,
    make_cost_model as _make_cost_model,
    make_risk_limits as _make_risk_limits,
    normalize_signals,
    signals_to_target_weights,
)
from quant.features.signal_generation import make_strategy as _make_strategy


def load_experiment() -> dict[str, Any]:
    return _load_experiment(PROFILE)


def load_prices() -> pd.DataFrame:
    return load_prices_from_experiment(PROFILE)


def build_tradable_universe(prices: pd.DataFrame) -> pd.DataFrame:
    return _build_tradable_universe(prices, profile=PROFILE)


def make_strategy():
    return _make_strategy(PROFILE)


def validate_strategy_data(prices: pd.DataFrame) -> None:
    """按共享 Strategy Specification 校验研究数据契约。"""
    exp = load_experiment()
    strategy = exp["strategy"]
    data = exp.get("data", {})
    financial = data.get("financial", {})
    coverage = data.get("coverage", {})
    financial_factor = strategy.get("financial_factor", {})
    errors = precheck_data(
        prices,
        skip_staleness=True,
        require_financials=float(
            strategy.get("factor_weights", {}).get("value", 0)
        ) > 0,
        min_financial_coverage=float(
            financial.get("min_latest_coverage", 0.80)
        ),
        min_financial_metrics=int(
            financial_factor.get("min_metrics_per_stock", 3)
        ),
    )
    if coverage.get("enabled", False):
        coverage_cfg = dict(coverage)
        configured_manifest = coverage_cfg.get("manifest_path")
        if configured_manifest:
            manifest_path = Path(configured_manifest)
            if not manifest_path.is_absolute():
                manifest_path = REPO_ROOT / manifest_path
            coverage_cfg["manifest_path"] = str(manifest_path)
        default_manifest = coverage_manifest_path(
            REPO_ROOT
            / data.get("cache_dir", data.get("csv_dir", "data/prices"))
            / data.get("cache_file", "prices.parquet")
        )
        coverage_report = assess_configured_price_coverage(
            prices,
            coverage_config=coverage_cfg,
            default_manifest_path=default_manifest,
        )
        coverage_report.write(
            _ensure_report_dir("data_quality") / "latest_coverage.json"
        )
        errors.extend(coverage_report.errors)
    if errors:
        raise RuntimeError("研究数据不满足共享策略契约: " + "; ".join(errors))


def alpha_bench_validity_issues(
    experiment: dict[str, Any],
    prices: pd.DataFrame,
) -> tuple[str, ...]:
    """把数据 Adapter 的时点证据转换为 Alpha Bench 有效性问题。"""
    data = experiment.get("data", {})
    coverage = data.get("coverage", {})
    issues: list[str] = []
    if not coverage.get("enabled", False):
        issues.append("coverage_contract_disabled")
    else:
        configured = coverage.get("manifest_path")
        if configured:
            manifest_path = Path(configured)
            if not manifest_path.is_absolute():
                manifest_path = REPO_ROOT / manifest_path
        else:
            cache_path = (
                REPO_ROOT
                / data.get("cache_dir", data.get("csv_dir", "data/prices"))
                / data.get("cache_file", "prices.parquet")
            )
            manifest_path = coverage_manifest_path(cache_path)
        manifest = load_coverage_manifest(manifest_path)
        if manifest.get("membership_mode") != "point_in_time":
            issues.append("universe_membership_not_point_in_time")

    value_weight = float(
        experiment.get("strategy", {})
        .get("factor_weights", {})
        .get("value", 0)
    )
    if value_weight > 0:
        if "financial_ann_date" not in prices.columns:
            issues.append("financial_pit_evidence_missing")
        else:
            dates = pd.to_datetime(prices["date"], errors="coerce")
            announced = pd.to_datetime(
                prices["financial_ann_date"], errors="coerce"
            )
            lag = int(data.get("financial", {}).get("announcement_lag_days", 1))
            if ((announced + pd.Timedelta(days=lag)) > dates).fillna(False).any():
                issues.append("financial_pit_temporal_violation")
    return tuple(issues)


def factor_exposure_validity_issues(
    experiment: dict[str, Any],
    prices: pd.DataFrame,
) -> tuple[str, ...]:
    """暴露审查继承研究完整性，并要求行业元数据符合 PIT。"""
    issues = list(alpha_bench_validity_issues(experiment, prices))
    provider = str(
        experiment.get("data", {})
        .get("metadata", {})
        .get("provider", "")
    ).lower()
    if provider not in {"pit", "point_in_time"}:
        issues.append("industry_metadata_not_point_in_time")
    return tuple(dict.fromkeys(issues))


def make_cost_model(*, stress: bool = False):
    return _make_cost_model(stress=stress, profile=PROFILE)


def make_risk_limits():
    return _make_risk_limits(profile=PROFILE)


def ensure_report_dir(*parts: str) -> Path:
    return _ensure_report_dir(*parts, profile=PROFILE)


def begin_run_card(
    run_type: str,
    output_dir: str | Path,
    experiment: dict[str, Any],
) -> ResearchRunCard:
    """创建研究侧 Run Card；不复用日常运维的 Run Manifest。"""
    trust = experiment.get("trust", {})
    config_paths = [
        REPO_ROOT / "config" / "strategy.yaml",
        CONFIG_DIR / "experiment.yaml",
        CONFIG_DIR / "hypotheses.yaml",
        CONFIG_DIR / "costs.yaml",
        CONFIG_DIR / "risk_limits.yaml",
        CONFIG_DIR / "universe.yaml",
    ]
    return ResearchRunCard(
        run_type=run_type,
        output_dir=output_dir,
        repo_root=REPO_ROOT,
        config=experiment,
        config_paths=config_paths,
        random_seed=int(trust.get("random_seed", 20260726)),
        include_packages=bool(
            trust.get("include_environment_packages", True)
        ),
    )


def trusted_research_run(run_type: str):
    """把正式研究入口包裹为成功或失败都落卡的可信运行。"""

    def decorate(function: Callable):
        @wraps(function)
        def wrapped(*args, **kwargs):
            experiment = load_experiment()
            strategy_name = experiment["strategy"].get("name", "strategy")
            if run_type == "paper":
                output_dir = _ensure_report_dir(
                    "paper",
                    datetime.now().strftime("%Y-%m-%d"),
                    profile=PROFILE,
                )
            else:
                output_dir = _ensure_report_dir(
                    run_type,
                    strategy_name,
                    profile=PROFILE,
                )
            with begin_run_card(run_type, output_dir, experiment) as run_card:
                kwargs["run_card"] = run_card
                return function(*args, **kwargs)

        return wrapped

    return decorate


__all__ = [
    "RESEARCH_ROOT",
    "REPO_ROOT",
    "CONFIG_DIR",
    "REPORTS_DIR",
    "PROFILE",
    "load_yaml",
    "load_experiment",
    "load_prices",
    "build_tradable_universe",
    "make_strategy",
    "validate_strategy_data",
    "alpha_bench_validity_issues",
    "factor_exposure_validity_issues",
    "make_cost_model",
    "make_risk_limits",
    "normalize_signals",
    "signals_to_target_weights",
    "build_target_weights",
    "precheck_data",
    "ensure_report_dir",
    "begin_run_card",
    "trusted_research_run",
]
