from quant.common.config import (
    PROFILE_OPS,
    PROFILE_RESEARCH,
    load_experiment,
    load_strategy_config,
)
from quant.features.signal_generation import make_strategy


def test_research_and_ops_share_one_strategy_specification() -> None:
    shared = load_strategy_config()
    ops = load_experiment(PROFILE_OPS)
    research = load_experiment(PROFILE_RESEARCH)

    assert ops["strategy"] == shared
    assert research["strategy"] == shared
    assert shared["n_holdings"] == 10
    assert ops["portfolio"]["rebalance_mode"] == "hold_review"
    assert research["portfolio"]["rebalance_mode"] == "hold_review"
    assert (
        ops["portfolio"]["hold_buffer"]
        == research["portfolio"]["hold_buffer"]
        == 40
    )
    assert shared["n_holdings"] + ops["portfolio"]["hold_buffer"] == 50


def test_strategy_factory_builds_same_strategy_for_both_profiles() -> None:
    ops = make_strategy(PROFILE_OPS)
    research = make_strategy(PROFILE_RESEARCH)

    assert type(ops) is type(research)
    assert ops == research
