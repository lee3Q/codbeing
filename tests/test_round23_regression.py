from __future__ import annotations

import itertools
import json

import pytest

from codbeing.bridge import BRIDGE_PROTOCOL, BridgeProtocolError, run_bridge_request
from codbeing.judgment import (
    JudgmentEnvironment,
    JudgmentPersona,
    JudgmentValidationError,
    Offer,
)
from codbeing.trust import (
    BayesianTrustPosterior,
    TrustObservation,
    TrustValidationError,
    brier_score,
    calibration_metrics,
)


def test_calibration_rejects_unbounded_forecast_iterators() -> None:
    with pytest.raises(TrustValidationError, match="probabilities must contain no more than 100000"):
        brier_score(itertools.repeat(0.5), [False])


def test_update_many_bounds_history_and_keeps_batch_update_linear() -> None:
    with pytest.raises(TrustValidationError, match="observations must contain no more than 100000"):
        BayesianTrustPosterior().update_many(itertools.repeat("honest_delivery"))

    sequential = BayesianTrustPosterior().update("honest_delivery").update("warranty_breached")
    batched = BayesianTrustPosterior().update_many(
        ["honest_delivery", "warranty_breached"]
    )
    assert batched == sequential


def test_serialized_trust_inputs_reject_unknown_fields() -> None:
    with pytest.raises(TrustValidationError, match="observation contains unknown field"):
        TrustObservation.from_dict({"outcome": "honest_delivery", "confidence": 1.0})
    with pytest.raises(TrustValidationError, match="posterior contains unknown field"):
        BayesianTrustPosterior.from_dict({"observations": [], "source": "untrusted"})


def test_direct_posterior_construction_preserves_observation_evidence() -> None:
    with pytest.raises(TrustValidationError, match="inconsistent with observations"):
        BayesianTrustPosterior(
            alpha=1.0,
            beta=1.0,
            observations=(TrustObservation("honest_delivery"),),
        )


def test_calibration_metrics_bound_direct_sample_size() -> None:
    with pytest.raises(TrustValidationError, match="sample_size must be <= 100000"):
        from codbeing.trust import CalibrationMetrics

        CalibrationMetrics(brier=0.0, ece=0.0, sample_size=100001, bins=1)


@pytest.mark.parametrize(
    "factory",
    [JudgmentPersona.from_dict, JudgmentEnvironment.from_dict, Offer.from_dict],
)
def test_judgment_models_wrap_mapping_iteration_failures(factory) -> None:
    class ExplodingMapping(dict):
        def __iter__(self):
            raise RuntimeError("untrusted mapping iteration failed")

    with pytest.raises(JudgmentValidationError, match="could not be decoded"):
        factory(ExplodingMapping())


def test_bridge_wraps_mapping_membership_failures() -> None:
    class ExplodingMapping(dict):
        def __contains__(self, key):
            raise RuntimeError("untrusted mapping membership failed")

    with pytest.raises(BridgeProtocolError, match="request could not be decoded"):
        run_bridge_request(ExplodingMapping())


def test_bridge_results_feed_calibration_metrics_in_a_two_round_journey() -> None:
    first = run_bridge_request(
        {
            "protocol": BRIDGE_PROTOCOL,
            "version": 1,
            "operation": "cohort_round",
            "cohort_id": "round23",
            "seed": 23,
            "round_index": 0,
            "environment": {"information_asymmetry": 0.2},
            "offer": {"price": 0.7, "value": 1.0},
        }
    )
    second = run_bridge_request(
        {
            "protocol": BRIDGE_PROTOCOL,
            "version": 1,
            "operation": "cohort_round",
            "cohort_id": "round23",
            "seed": 23,
            "round_index": 1,
            "environment": {"information_asymmetry": 0.8},
            "offer": {"price": 0.7, "value": 1.0},
            "cohort": first["cohort"],
            "observations": [
                {"persona_id": "human30-01", "promise_broken": True},
                {"persona_id": "human30-02", "defect_observed": True},
            ],
        }
    )
    probabilities = [result["action_probabilities"]["accept"] for result in second["results"]]
    outcomes = [result["decision"] == "accept" for result in second["results"]]
    metrics = calibration_metrics(probabilities, outcomes, bins=5)

    assert metrics.sample_size == 30
    assert 0.0 <= metrics.brier_score <= 1.0
    assert 0.0 <= metrics.expected_calibration_error <= 1.0
    json.dumps({"first": first, "second": second, "calibration": metrics.to_dict()}, allow_nan=False)
