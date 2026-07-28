from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.research.risk_xray import RiskXRayPolicy, analyze_risk_xray
from quant.risk import RiskLimits


def _inputs():
    dates = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    weights = pd.DataFrame(
        [
            [0.0, 0.0, 0.0],
            [0.6, 0.3, 0.1],
            [0.4, 0.35, 0.25],
        ],
        index=dates,
        columns=["A", "B", "C"],
    )
    returns = pd.Series([0.0, -0.02, 0.01], index=dates, name="return")
    turnover = pd.Series([0.0, 1.0, 0.2], index=dates, name="turnover")
    cost = pd.Series([0.0, 0.002, 0.0004], index=dates, name="cost")
    prices = pd.DataFrame(
        [
            {"date": date, "code": code, "industry": industry}
            for date in dates
            for code, industry in [
                ("A", "科技"),
                ("B", "科技"),
                ("C", "金融"),
            ]
        ]
    )
    nav = [1.0, 0.98, 0.9898]
    ledger = pd.DataFrame(
        {
            "date": dates,
            "nav": nav,
            "cash": [1.0, 0.0, 0.0],
            "holdings_value": [0.0, 0.98, 0.9898],
            "n_holdings": [0, 3, 3],
            "turnover": turnover.to_numpy(),
            "trade_cost": [0.0, 0.002, 0.0004],
            "blocked_orders": [0, 1, 0],
            "stale_price_holdings": [0, 0, 0],
            "conservation_error": [0.0, 0.0, 0.0],
        }
    )
    return weights, returns, prices, turnover, cost, ledger


def _policy(**overrides) -> RiskXRayPolicy:
    values = {
        "min_return_days": 3,
        "var_confidence": 0.95,
        "concentration_top_n": 5,
        "max_unknown_industry_weight": 0.01,
        "market_shock": -0.10,
        "industry_shock": -0.15,
        "single_name_shock": -0.20,
        "tolerance": 1e-8,
    }
    values.update(overrides)
    return RiskXRayPolicy(**values)


def _limits(**overrides) -> RiskLimits:
    values = {
        "max_single_weight": 0.50,
        "max_industry_weight": 0.70,
        "min_holdings": 3,
        "gross_leverage": 1.0,
    }
    values.update(overrides)
    return RiskLimits(**values)


def _analyze(**overrides):
    weights, returns, prices, turnover, cost, ledger = _inputs()
    values = {
        "weights": weights,
        "daily_returns": returns,
        "prices": prices,
        "turnover": turnover,
        "cost": cost,
        "ledger": ledger,
        "limits": _limits(),
        "policy": _policy(),
        "run_id": "risk-run-001",
        "validity_issues": (),
    }
    values.update(overrides)
    return analyze_risk_xray(**values)


def test_actual_portfolio_concentration_industry_and_breaches() -> None:
    result = _analyze()

    assert result.overall_state == "complete"
    assert result.risk_state == "breached"
    assert result.auto_modify_strategy is False
    assert len(result.positions) == 6

    daily = result.daily.set_index("date")
    second = daily.loc["2024-01-03"]
    assert second["gross_exposure"] == pytest.approx(1.0)
    assert second["cash_weight"] == pytest.approx(0.0)
    assert second["max_single_weight"] == pytest.approx(0.6)
    assert second["top_n_concentration"] == pytest.approx(1.0)
    assert second["hhi"] == pytest.approx(0.46)
    assert second["effective_n"] == pytest.approx(1 / 0.46)
    assert second["max_industry_weight"] == pytest.approx(0.9)
    assert second["blocked_orders"] == 1

    breaches = set(
        zip(
            result.breaches["date"],
            result.breaches["scope"],
            result.breaches["key"],
        )
    )
    assert ("2024-01-03", "position", "A") in breaches
    assert ("2024-01-03", "industry", "科技") in breaches
    assert ("2024-01-04", "industry", "科技") in breaches


def test_stress_scenarios_use_latest_actual_weights() -> None:
    result = _analyze()
    stress = result.stress.set_index("scenario")

    assert stress.loc["market_shock", "projected_return"] == pytest.approx(-0.10)
    assert stress.loc["top_industry_shock", "subject"] == "科技"
    assert stress.loc[
        "top_industry_shock", "projected_return"
    ] == pytest.approx(-0.1125)
    assert stress.loc["largest_position_shock", "subject"] == "A"
    assert stress.loc[
        "largest_position_shock", "projected_return"
    ] == pytest.approx(-0.08)


def test_report_includes_tail_turnover_cost_and_methodology() -> None:
    result = _analyze()
    report = result.report()
    summary = report["summary"]

    assert summary["n_return_days"] == 3
    assert summary["annualized_volatility"] > 0
    assert summary["max_drawdown"] == pytest.approx(-0.02)
    assert summary["historical_var_loss"] >= 0
    assert summary["historical_cvar_loss"] >= 0
    assert summary["total_turnover"] == pytest.approx(1.2)
    assert summary["total_cost"] == pytest.approx(0.0024)
    assert report["methodology"]["size_exposure"]["proxy_used"] is False
    assert report["auto_modify_strategy"] is False


def test_limit_breach_is_risk_evidence_not_invalid_evidence() -> None:
    result = _analyze()

    assert result.risk_state == "breached"
    assert result.overall_state == "complete"
    result.require_valid()
    with pytest.raises(ValueError, match="风险限额突破"):
        result.require_acceptable()


def test_external_pit_issue_invalidates_claim_but_keeps_counterfactuals() -> None:
    result = _analyze(
        validity_issues=("industry_metadata_not_point_in_time",)
    )

    assert result.overall_state == "invalid"
    assert result.risk_state == "breached"
    assert not result.daily.empty
    assert not result.stress.empty
    with pytest.raises(ValueError, match="Risk X-Ray 无效"):
        result.require_valid()


def test_missing_positive_position_metadata_fails_closed_without_shrinking() -> None:
    weights, returns, prices, turnover, cost, ledger = _inputs()
    prices = prices[
        ~(
            (prices["date"] == pd.Timestamp("2024-01-04"))
            & (prices["code"] == "C")
        )
    ]

    result = _analyze(
        weights=weights,
        daily_returns=returns,
        prices=prices,
        turnover=turnover,
        cost=cost,
        ledger=ledger,
    )

    assert result.overall_state == "invalid"
    assert "portfolio_industry_metadata_missing:1" in result.validity_issues
    latest = result.daily.set_index("date").loc["2024-01-04"]
    assert latest["unknown_industry_weight"] == pytest.approx(0.25)


def test_unknown_industry_weight_contract_is_fail_closed() -> None:
    weights, returns, prices, turnover, cost, ledger = _inputs()
    prices.loc[prices["code"] == "C", "industry"] = "UNKNOWN"

    result = _analyze(
        weights=weights,
        daily_returns=returns,
        prices=prices,
        turnover=turnover,
        cost=cost,
        ledger=ledger,
    )

    assert result.overall_state == "invalid"
    assert "unknown_industry_weight_above_contract" in result.validity_issues


def test_short_history_is_explicitly_insufficient_not_invalid() -> None:
    result = _analyze(policy=_policy(min_return_days=4))

    assert result.overall_state == "insufficient_data"
    assert result.risk_state == "breached"
    assert "min_return_days" in result.validity_issues
    result.require_valid()


def test_ledger_contradiction_invalidates_detailed_evidence() -> None:
    *_, ledger = _inputs()
    ledger.loc[1, "n_holdings"] = 2

    result = _analyze(ledger=ledger)

    assert result.overall_state == "invalid"
    assert "ledger_n_holdings_mismatch:2024-01-03" in result.validity_issues


@pytest.mark.parametrize(
    "mutation",
    ["duplicate_weight_date", "negative_weight", "duplicate_price_key"],
)
def test_structural_identity_and_long_only_contract_rejected(
    mutation: str,
) -> None:
    weights, returns, prices, turnover, cost, ledger = _inputs()
    if mutation == "duplicate_weight_date":
        weights.index = pd.DatetimeIndex(
            [
                pd.Timestamp("2024-01-02 00:00"),
                pd.Timestamp("2024-01-02 12:00"),
                pd.Timestamp("2024-01-04"),
            ]
        )
    elif mutation == "negative_weight":
        weights.iloc[1, 0] = -0.01
    else:
        prices = pd.concat([prices, prices.iloc[[0]]], ignore_index=True)

    with pytest.raises(ValueError):
        _analyze(
            weights=weights,
            daily_returns=returns,
            prices=prices,
            turnover=turnover,
            cost=cost,
            ledger=ledger,
        )


def test_input_frames_are_not_mutated() -> None:
    weights, returns, prices, turnover, cost, ledger = _inputs()
    originals = [
        value.copy(deep=True)
        for value in (weights, returns, prices, turnover, cost, ledger)
    ]

    _analyze(
        weights=weights,
        daily_returns=returns,
        prices=prices,
        turnover=turnover,
        cost=cost,
        ledger=ledger,
    )

    for actual, expected in zip(
        (weights, returns, prices, turnover, cost, ledger), originals
    ):
        if isinstance(actual, pd.DataFrame):
            pd.testing.assert_frame_equal(actual, expected)
        else:
            pd.testing.assert_series_equal(actual, expected)


def test_artifacts_are_deterministic_self_describing_and_hashed(tmp_path) -> None:
    first = _analyze()
    second = _analyze()

    assert first.daily["snapshot_sha256"].tolist() == second.daily[
        "snapshot_sha256"
    ].tolist()
    assert first.report()["report_sha256"] == second.report()["report_sha256"]

    artifacts = first.write(tmp_path)
    assert {path.name for path in artifacts} == {
        "risk_xray_positions.csv",
        "risk_xray_daily.csv",
        "risk_xray_industries.csv",
        "risk_xray_breaches.csv",
        "risk_xray_stress.csv",
        "risk_xray_report.json",
        "risk_xray.md",
    }
    report = json.loads((tmp_path / "risk_xray_report.json").read_text("utf-8"))
    assert report["schema_version"] == 1
    assert report["run_id"] == "risk-run-001"
    assert len(report["artifact_records"]) == 6

def test_actual_100_percent_position_exposes_execution_normalization_breach() -> None:
    weights, returns, prices, turnover, cost, ledger = _inputs()
    weights.loc[pd.Timestamp("2024-01-03")] = [1.0, 0.0, 0.0]
    ledger.loc[1, "n_holdings"] = 1
    result = _analyze(
        weights=weights,
        daily_returns=returns,
        prices=prices,
        turnover=turnover,
        cost=cost,
        ledger=ledger,
        limits=_limits(max_single_weight=0.10, min_holdings=10),
    )

    event = result.breaches[result.breaches["date"] == "2024-01-03"]
    assert "SINGLE_WEIGHT_LIMIT_BREACH" in set(event["breach_code"])
    assert "MIN_HOLDINGS_LIMIT_BREACH" in set(event["breach_code"])
    assert result.risk_state == "breached"


def test_post_investment_cash_is_min_holdings_breach_not_warmup() -> None:
    weights, returns, prices, turnover, cost, _ = _inputs()
    weights.loc[pd.Timestamp("2024-01-04")] = 0.0

    result = _analyze(
        weights=weights,
        daily_returns=returns,
        prices=prices,
        turnover=turnover,
        cost=cost,
        ledger=None,
    )

    min_breaches = result.breaches[
        result.breaches["breach_code"] == "MIN_HOLDINGS_LIMIT_BREACH"
    ]
    assert "2024-01-02" not in set(min_breaches["date"])
    assert "2024-01-04" in set(min_breaches["date"])


def test_detailed_trade_and_ledger_cost_mismatch_is_invalid() -> None:
    trades = pd.DataFrame(
        [
            {
                "execute_date": "2024-01-03",
                "code": "A",
                "status": "filled",
                "cost": 0.003,
            },
            {
                "execute_date": "2024-01-03",
                "code": "D",
                "status": "blocked",
                "cost": 0.0,
            },
        ]
    )

    result = _analyze(trades=trades)

    assert result.execution_evidence == "detailed_trades_and_ledger"
    assert result.overall_state == "invalid"
    assert "trade_ledger_cost_mismatch:2024-01-03" in result.validity_issues


def test_aggregate_trade_adapter_is_explicitly_insufficient() -> None:
    trades = pd.DataFrame(
        [
            {
                "signal_date": "2024-01-02",
                "execute_date": "2024-01-03",
                "turnover": 1.0,
                "cost": 0.002,
                "blocked_count": 1,
            }
        ]
    )

    result = _analyze(trades=trades, ledger=None)

    assert result.execution_evidence == "aggregate_trades"
    assert result.overall_state == "insufficient_data"
    assert "execution_evidence_insufficient" in result.validity_issues
