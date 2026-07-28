"""正式研究入口的可信运行装饰器测试。"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from research.pipeline import _common


def test_decorator_resolves_output_and_injects_card(tmp_path) -> None:
    experiment = {"strategy": {"name": "demo"}}
    context = MagicMock()
    run_card = object()
    context.__enter__.return_value = run_card
    context.__exit__.return_value = False

    with patch.object(_common, "load_experiment", return_value=experiment):
        with patch.object(
            _common,
            "_ensure_report_dir",
            return_value=tmp_path / "backtest" / "demo",
        ) as ensure:
            with patch.object(
                _common, "begin_run_card", return_value=context
            ) as begin:

                @_common.trusted_research_run("backtest")
                def entrypoint(*, run_card):
                    assert run_card is context.__enter__.return_value
                    return "ok"

                assert entrypoint() == "ok"

    ensure.assert_called_once_with(
        "backtest", "demo", profile=_common.PROFILE
    )
    begin.assert_called_once_with(
        "backtest", tmp_path / "backtest" / "demo", experiment
    )


def test_decorator_passes_failure_to_context(tmp_path) -> None:
    experiment = {"strategy": {"name": "demo"}}
    context = MagicMock()
    context.__enter__.return_value = object()
    context.__exit__.return_value = False

    with patch.object(_common, "load_experiment", return_value=experiment):
        with patch.object(
            _common, "_ensure_report_dir", return_value=tmp_path
        ):
            with patch.object(
                _common, "begin_run_card", return_value=context
            ):

                @_common.trusted_research_run("research")
                def entrypoint(*, run_card):
                    raise RuntimeError("pipeline failed")

                with pytest.raises(RuntimeError, match="pipeline failed"):
                    entrypoint()

    exit_args = context.__exit__.call_args.args
    assert exit_args[0] is RuntimeError
    assert str(exit_args[1]) == "pipeline failed"
