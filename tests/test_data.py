"""数据层不变量测试（真实数据格式）。"""
from __future__ import annotations

import pandas as pd
import pytest

from quant.data import clean_prices, build_universe
from quant.data.loader import CSVLoader, REQUIRED_COLUMNS
from quant.features.data_ingestion import prices as prices_module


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


def test_csv_loader_uses_explicit_safe_cache_filename(
    tmp_path,
    mock_prices,
):
    mock_prices.to_parquet(tmp_path / "prices_pit.parquet", index=False)

    loaded = CSVLoader(
        data_dir=tmp_path,
        filename="prices_pit.parquet",
    ).load_prices()

    assert len(loaded) == len(mock_prices)
    with pytest.raises(ValueError, match="安全文件名"):
        CSVLoader(data_dir=tmp_path, filename="../prices.parquet").load_prices()


def test_experiment_loader_cache_override_is_explicit(
    tmp_path,
    mock_prices,
    monkeypatch,
):
    mock_prices.to_parquet(tmp_path / "prices.parquet", index=False)
    experiment = {
        "data": {
            "loader": "csv",
            "csv_dir": ".",
            "cache_file": "prices_pit.parquet",
            "start": str(mock_prices["date"].min().date()),
            "aggregate_intraday_to_daily": False,
            "coverage": {"membership": {"required": True}},
            "financial": {
                "enabled": True,
                "panel_path": "missing_financials.parquet",
            },
        }
    }
    monkeypatch.setattr(
        prices_module,
        "load_experiment",
        lambda profile: experiment,
    )
    monkeypatch.setattr(prices_module, "get_repo_root", lambda: tmp_path)

    loaded = prices_module.load_prices_from_experiment(
        "research",
        require_pit_membership=False,
        cache_file_override="prices.parquet",
        attach_financials=False,
    )

    assert len(loaded) == len(mock_prices)
    with pytest.raises(FileNotFoundError, match="prices_pit.parquet"):
        prices_module.load_prices_from_experiment(
            "research",
            require_pit_membership=False,
            attach_financials=False,
        )
