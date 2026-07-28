from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from quant.paper.portfolio import PortfolioState, load_state, save_state
from scripts.reset_paper_account import reset_paper_account


def test_reset_paper_account_archives_and_starts_from_previous_session(tmp_path: Path):
    state_path = tmp_path / "portfolio_state.json"
    nav_path = tmp_path / "nav_history.csv"
    archive = tmp_path / "archive"
    save_state(
        state_path,
        PortfolioState(
            nav=0.2,
            cash=0.0,
            holdings={"600519": 0.02},
            last_signal_date="2026-07-22",
            last_execute_date="2026-07-22",
        ),
    )
    pd.DataFrame(
        [{"date": "2026-07-22", "nav": 0.2}]
    ).to_csv(nav_path, index=False)

    result = reset_paper_account(
        state_path=state_path,
        nav_history_path=nav_path,
        archive_dir=archive,
        effective_date="2026-07-23",
        initial_nav=1.0,
        apply=True,
    )

    new_state = load_state(state_path)
    assert new_state.nav == 1.0
    assert new_state.cash == 1.0
    assert new_state.holdings == {}
    assert new_state.last_signal_date == "2026-07-22"
    assert new_state.last_execute_date == "2026-07-22"
    assert (archive / "portfolio_state.json").exists()
    assert (archive / "nav_history.csv").exists()
    manifest = json.loads((archive / "reset_manifest.json").read_text("utf-8"))
    assert manifest["before"]["state"]["nav"] == 0.2
    assert result["effective_date"] == "2026-07-23"
    history = pd.read_csv(nav_path)
    assert history.to_dict("records") == [{"date": "2026-07-22", "nav": 1.0}]


def test_reset_paper_account_preview_does_not_write(tmp_path: Path):
    state_path = tmp_path / "portfolio_state.json"
    nav_path = tmp_path / "nav_history.csv"
    save_state(state_path, PortfolioState(nav=0.5, cash=0.5))

    result = reset_paper_account(
        state_path=state_path,
        nav_history_path=nav_path,
        archive_dir=tmp_path / "archive",
        effective_date="2026-07-23",
        initial_nav=1.0,
        apply=False,
    )

    assert result["applied"] is False
    assert load_state(state_path).nav == 0.5
    assert not (tmp_path / "archive").exists()
