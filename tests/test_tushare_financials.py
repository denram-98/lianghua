import pandas as pd

from quant.data.tushare_financials import (
    FINANCIAL_COLUMNS,
    align_financials_to_daily,
    needs_financial_enrich,
)


def test_needs_financial_enrich_missing_columns():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "code": ["600519"],
            "close": [10.0],
        }
    )
    assert needs_financial_enrich(df) is True


def test_align_financials_pit_lag():
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-03-01", "2024-04-15", "2024-05-01"]),
            "code": ["600519", "600519", "600519"],
            "close": [10.0, 10.5, 11.0],
        }
    )
    fin = pd.DataFrame(
        {
            "code": ["600519"],
            "ann_date": pd.to_datetime(["2024-04-10"]),
            "end_date": pd.to_datetime(["2024-03-31"]),
            "roe": [20.0],
            "roa": [10.0],
            "gross_margin": [50.0],
            "net_margin": [25.0],
            "eps": [1.5],
            "profit_yoy": [12.0],
            "revenue_yoy": [8.0],
        }
    )
    out = align_financials_to_daily(prices, fin, announcement_lag_days=1)
    assert pd.isna(out.loc[out["date"] == "2024-03-01", "roe"].iloc[0])
    assert out.loc[out["date"] == "2024-04-15", "roe"].iloc[0] == 20.0
    assert out.loc[out["date"] == "2024-05-01", "roe"].iloc[0] == 20.0
    for col in FINANCIAL_COLUMNS:
        assert col in out.columns


def test_align_financials_preserves_later_restatement_version():
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-04-15", "2024-05-15"]),
            "code": ["600519", "600519"],
            "close": [10.0, 11.0],
        }
    )
    fin = pd.DataFrame(
        {
            "code": ["600519", "600519"],
            "ann_date": pd.to_datetime(["2024-04-10", "2024-05-10"]),
            "end_date": pd.to_datetime(["2024-03-31", "2024-03-31"]),
            "roe": [10.0, 20.0],
        }
    )

    out = align_financials_to_daily(prices, fin, announcement_lag_days=1)

    assert out.loc[out["date"] == "2024-04-15", "roe"].iloc[0] == 10.0
    assert out.loc[out["date"] == "2024-05-15", "roe"].iloc[0] == 20.0
    assert out.loc[
        out["date"] == "2024-05-15", "financial_ann_date"
    ].iloc[0] == pd.Timestamp("2024-05-10")
