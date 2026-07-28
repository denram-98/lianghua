"""日线因子研究的数据频率回归测试。"""
from __future__ import annotations

import pandas as pd
import pytest

from research.pipeline.run_research import forward_returns
from research.pipeline._common import load_experiment
from quant.data.resample import trim_incomplete_latest_sessions
from quant.research import AlphaBenchPolicy


def test_research_profile_enables_daily_aggregation() -> None:
    experiment = load_experiment()

    assert experiment["data"]["aggregate_intraday_to_daily"] is True


def test_research_profile_locks_strict_alpha_bench_policy() -> None:
    experiment = load_experiment()
    research = experiment["research"]
    policy = AlphaBenchPolicy(
        forward_days=int(research["forward_days"]),
        **research["alpha_bench"],
    )

    assert policy.fixed_oos_start == "2024-01-01"
    assert policy.fixed_oos_end == "2024-12-31"
    assert policy.random_trials >= 200
    assert policy.step_months >= policy.test_months
    assert policy.min_signal_label_ratio >= 0.90


def test_forward_returns_rejects_intraday_rows() -> None:
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2024-01-02 09:35",
                    "2024-01-02 09:40",
                    "2024-01-03 09:35",
                ]
            ),
            "code": ["600519", "600519", "600519"],
            "close": [10.0, 10.1, 10.2],
        }
    )

    with pytest.raises(ValueError, match="日线"):
        forward_returns(prices, days=1)


def test_forward_returns_uses_trading_day_rows() -> None:
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2024-01-05", "2024-01-08", "2024-01-09"]
            ),
            "code": ["600519", "600519", "600519"],
            "close": [10.0, 11.0, 12.1],
        }
    )

    result = forward_returns(prices, days=1).reset_index(drop=True)

    assert result["date"].tolist() == [
        pd.Timestamp("2024-01-05"),
        pd.Timestamp("2024-01-08"),
    ]
    assert result["forward_return"].tolist() == pytest.approx([0.1, 0.1])


def test_forward_returns_never_crosses_stock_boundary() -> None:
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2024-01-02",
                    "2024-01-03",
                    "2024-01-02",
                    "2024-01-03",
                ]
            ),
            "code": ["000001", "000001", "600519", "600519"],
            "close": [10.0, 11.0, 100.0, 80.0],
        }
    )

    result = forward_returns(prices, days=1).sort_values("code")

    assert result[["date", "code"]].to_dict(orient="records") == [
        {"date": pd.Timestamp("2024-01-02"), "code": "000001"},
        {"date": pd.Timestamp("2024-01-02"), "code": "600519"},
    ]
    assert result["forward_return"].tolist() == pytest.approx([0.1, -0.2])


def test_trim_incomplete_latest_sessions_removes_partial_tail() -> None:
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2024-01-02",
                    "2024-01-02",
                    "2024-01-03",
                    "2024-01-03",
                    "2024-01-04",
                ]
            ),
            "code": ["000001", "600519", "000001", "600519", "000001"],
            "close": [1, 2, 1, 2, 1],
        }
    )

    out = trim_incomplete_latest_sessions(
        prices, min_cross_section_ratio=0.90
    )

    assert out["date"].max() == pd.Timestamp("2024-01-03")
    assert len(out) == 4
