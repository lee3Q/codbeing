from __future__ import annotations

import math
import random

import pytest

from codbeing.bridge import BRIDGE_PROTOCOL, BridgeProtocolError, run_bridge_request
from codbeing.judgment import (
    DECISIONS,
    CounterfactualSensitivityEngine,
    JudgmentEnvironment,
    JudgmentPersona,
    JudgmentValidationError,
    Offer,
)
from codbeing.trust import (
    PROSPECT_ACTIONS,
    BayesianTrustPosterior,
    TrustValidationError,
    brier_score,
    prospect_action_probabilities,
)


@pytest.mark.parametrize("factory", [JudgmentPersona.from_dict, JudgmentEnvironment.from_dict, Offer.from_dict])
def test_model_mappings_with_non_string_keys_are_rejected_as_domain_errors(factory) -> None:
    with pytest.raises(JudgmentValidationError, match="unknown field"):
        factory({1: "unexpected"})


def test_bridge_converts_mixed_key_persona_to_protocol_error() -> None:
    with pytest.raises(BridgeProtocolError, match="unknown field"):
        run_bridge_request(
            {
                "protocol": BRIDGE_PROTOCOL,
                "version": 1,
                "operation": "single_judgment",
                "environment": {},
                "persona": {1: "unexpected"},
            }
        )


def test_random_valid_trust_inputs_keep_action_probabilities_finite_and_normalized() -> None:
    rng = random.Random(1801)
    for _ in range(256):
        value = 10 ** rng.uniform(-12, 12)
        price = rng.random() * value * 2
        probabilities = prospect_action_probabilities(
            value=value,
            price=price,
            reference_price=rng.random() * value * 2,
            trust_score=rng.random(),
            urgency=rng.random(),
            scarcity=rng.random(),
            loss_aversion=10 ** rng.uniform(-6, 6),
            diminishing_sensitivity=10 ** rng.uniform(-6, 0),
            frame=rng.choice(("gain", "loss")),
        )
        assert set(probabilities) == set(PROSPECT_ACTIONS)
        assert all(math.isfinite(probability) for probability in probabilities.values())
        assert all(0.0 <= probability <= 1.0 for probability in probabilities.values())
        assert sum(probabilities.values()) == pytest.approx(1.0)


def test_counterfactual_sweep_is_order_independent_and_deduplicates_values() -> None:
    engine = CounterfactualSensitivityEngine()
    base = JudgmentEnvironment()
    ordered = engine.sweep(JudgmentPersona(), base, "time_urgency", [0.0, 0.4, 0.8, 1.0])
    shuffled = engine.sweep(JudgmentPersona(), base, "time_urgency", [0.8, 0.0, 0.4, 0.4, 1.0])

    assert ordered.to_dict() == shuffled.to_dict()
    assert [point.value for point in shuffled.points] == [0.0, 0.4, 0.8, 1.0]
    assert all(point.decision in DECISIONS for point in shuffled.points)


def test_trust_rejects_invalid_iterator_inputs_with_domain_errors() -> None:
    class InvalidIterator:
        def __iter__(self):
            raise RuntimeError("invalid iterator")

    with pytest.raises(TrustValidationError, match="must be iterable"):
        BayesianTrustPosterior().update_many(InvalidIterator())


def test_trust_wraps_runtime_failures_from_iterators() -> None:
    class FailingIterator:
        def __iter__(self):
            return self

        def __next__(self):
            raise RuntimeError("iterator failure")

    with pytest.raises(TrustValidationError, match="iterator failed"):
        BayesianTrustPosterior().update_many(FailingIterator())

    with pytest.raises(TrustValidationError, match="must be iterable"):
        brier_score(FailingIterator(), [True])
