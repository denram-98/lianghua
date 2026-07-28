"""Research Run Card 的可信记录契约。"""
from __future__ import annotations

import hashlib
import json
import random

import numpy as np
import pandas as pd
import pytest

from quant.research import ResearchRunCard


def _card(tmp_path, **kwargs) -> ResearchRunCard:
    config_path = tmp_path / "experiment.yaml"
    config_path.write_text("seed: 7\n", encoding="utf-8")
    return ResearchRunCard(
        run_type="research",
        output_dir=tmp_path / "reports",
        repo_root=tmp_path,
        config={
            "trust": {"random_seed": 7},
            "tushare_token": "must-not-leak",
        },
        config_paths=[config_path],
        random_seed=7,
        include_packages=False,
        **kwargs,
    )


def test_success_card_records_seed_data_config_git_environment_and_artifacts(
    tmp_path,
) -> None:
    artifact = tmp_path / "reports" / "summary.csv"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("metric,value\nic,0.03\n", encoding="utf-8")
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "code": ["600519", "600519"],
            "close": [10.0, 10.2],
        }
    )
    card = _card(tmp_path)

    with card as run:
        assert random.random() == pytest.approx(0.32383276483316237)
        assert np.random.random() == pytest.approx(0.07630828937395717)
        run.record_dataframe("prices", prices)
        run.record_artifacts(artifact)

    payload = json.loads(card.card_path.read_text("utf-8"))
    latest = json.loads(card.latest_path.read_text("utf-8"))
    assert payload == latest
    assert payload["status"] == "succeeded"
    assert payload["random_seed"] == 7
    assert payload["config"]["resolved"]["tushare_token"] == "<redacted>"
    assert payload["config"]["files"][0]["sha256"]
    assert payload["data"]["prices"]["rows"] == 2
    assert payload["data"]["prices"]["code_count"] == 1
    assert payload["data"]["prices"]["sha256"]
    assert payload["git"]["available"] is False
    assert payload["environment"]["python"]
    assert "packages" not in payload["environment"]
    artifact_record = payload["artifacts"][0]
    assert artifact_record["source_path"] == "reports/summary.csv"
    assert artifact_record["exists"] is True
    assert artifact_record["size_bytes"] == artifact.stat().st_size
    assert artifact_record["sha256"] == hashlib.sha256(
        artifact.read_bytes()
    ).hexdigest()
    snapshot = tmp_path / artifact_record["snapshot_path"]
    assert snapshot.read_bytes() == artifact.read_bytes()
    snapshot_bytes = snapshot.read_bytes()
    artifact.write_text("changed", encoding="utf-8")
    assert snapshot.read_bytes() == snapshot_bytes
    assert snapshot.read_bytes() != artifact.read_bytes()


def test_failed_card_is_persisted_without_swallowing_error(tmp_path) -> None:
    card = _card(tmp_path)

    with pytest.raises(ValueError, match="broken"):
        with card:
            raise ValueError("broken")

    payload = json.loads(card.card_path.read_text("utf-8"))
    assert payload["status"] == "failed"
    assert payload["error"] == {"type": "ValueError", "message": "broken"}


def test_missing_registered_artifact_is_explicit(tmp_path) -> None:
    card = _card(tmp_path)
    missing = tmp_path / "reports" / "missing.csv"

    with card as run:
        run.record_artifacts(missing)

    payload = json.loads(card.card_path.read_text("utf-8"))
    assert payload["artifacts"] == [
        {"source_path": "reports/missing.csv", "exists": False}
    ]
