from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def mock_prices() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2022-01-03", periods=140)
    codes = ["600519", "000001", "300750"]
    industries = {"600519": "饮料", "000001": "银行", "300750": "新能源"}
    base = {"600519": 1800.0, "000001": 12.0, "300750": 400.0}

    rows = []
    for code in codes:
        px = base[code]
        for dt in dates:
            ret = rng.normal(0.0005, 0.015)
            close = max(0.1, px * (1 + ret))
            open_ = px * (1 + rng.normal(0, 0.003))
            high = max(open_, close) * (1 + abs(rng.normal(0, 0.004)))
            low = min(open_, close) * (1 - abs(rng.normal(0, 0.004)))
            volume = int(rng.lognormal(12.0, 0.4))
            amount = volume * close
            rows.append(
                {
                    "date": dt,
                    "code": code,
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": volume,
                    "amount": amount,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                    "is_st": False,
                    "industry": industries[code],
                }
            )
            px = close

    return pd.DataFrame(rows)
