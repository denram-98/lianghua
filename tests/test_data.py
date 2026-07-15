"""数据层不变量测试（真实数据格式）。"""
from __future__ import annotations

import pandas as pd

from quant.data import clean_prices, build_universe
from quant.data.loader import REQUIRED_COLUMNS


def test_required_columns_present(mock_prices):
    for col in REQUIRED_COLUMNS:
        assert col in mock_prices.columns
    assert mock_prices["close"].gt(0).all()


def test_clean_prices_dedup(mock_prices):
    dup = mock_prices.iloc[:10]
    df = clean_prices(pd.concat([mock_prices, dup], ignore_index=True))
    assert df.duplicated(["code", "date"]).sum() == 0


def test_build_universe_flags(mock_prices):
    u = build_universe(mock_prices, min_amount=0, min_history_days=10)
    assert "tradeable" in u.columns
    early = u.groupby("code").head(9)
    assert not early["tradeable"].any()