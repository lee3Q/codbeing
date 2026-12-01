from __future__ import annotations

import json

import pytest
import codbeing.trust as trust_module

from codbeing import (
    BRIDGE_PROTOCOL,
    BayesianTrustPosterior,
    CalibrationMetrics,
    TrustValidationError,
    action_probabilities,
    brier_score,
    calibration_metrics,
    expected_calibration_error,
    prospect_value,
    prospect_willingness_to_pay,
    run_bridge_request,
)


def test_bayesian_posterior_updates_successes_and_betrayals() -> None:
    prior = BayesianTrustPosterior()
    trusted = prior.update("honest_delivery").update("warranty_honored")
    betrayed = trusted.update("warranty_breached")

    assert trusted.alpha == 3.0
    assert trusted.beta == 1.0
    assert betrayed.beta == 3.0
    assert betrayed.mean < trusted.mean
    assert betrayed.repeat_probability() < trusted.repeat_probability()
    assert betrayed.to_dict()["observations"][-1]["outcome"] == "warranty_breached"


def test_trust_updates_are_immutable_and_aliases_match() -> None:
    prior = BayesianTrustPosterior()
    updated = prior.update_many(["honest", "defect"])

    assert prior == BayesianTrustPosterior()
    assert updated.observations[0].outcome == "honest_delivery"
    assert updated.observations[1].outcome == "broken_good_defect"
    assert updated.predictive_probability("warranty_honored") == updated.mean
    assert updated.predictive_probability("warranty_breached") == 1.0 - updated.mean


def test_prospect_value_has_reference_dependence_and_loss_aversion() -> None:
    gain = prospect_value(0.25)
    loss = prospect_value(-0.25)

    assert gain > 0
    assert loss < 0
    assert abs(loss) > gain
    assert prospect_value(0.25, loss_aversion=3.0) == gain
    assert abs(prospect_value(-0.25, loss_aversion=3.0)) > abs(loss)


def test_comparative_statics_raise_trust_wtp_and_urgency_acceptance() -> None:
    wtp = [prospect_willingness_to_pay(1.0, trust_score=trust) for trust in (0.0, 0.4, 0.8, 1.0)]
    acceptance = [
        action_probabilities(value=1.0, price=0.7, urgency=urgency)["accept"]
        for urgency in (0.0, 0.4, 0.8, 1.0)
    ]

    assert wtp == sorted(wtp)
    assert len(set(wtp)) == len(wtp)
    assert acceptance == sorted(acceptance)
    assert len(set(acceptance)) == len(acceptance)


def test_loss_frame_changes_action_distribution() -> None:
    gain_frame = action_probabilities(value=1.0, price=0.8, reference_price=0.9, frame="gain")
    loss_frame = action_probabilities(value=1.0, price=0.8, reference_price=0.9, frame="loss")

    assert loss_frame != gain_frame
    assert sum(loss_frame.values()) == pytest.approx(1.0)
    assert sum(gain_frame.values()) == pytest.approx(1.0)


def test_calibration_metrics_and_boundary_validation() -> None:
    probabilities = [0.1, 0.8, 1.0, 0.0]
    outcomes = [False, True, True, False]
    metrics = calibration_metrics(probabilities, outcomes, bins=2)

    assert metrics.brier == pytest.approx(brier_score(probabilities, outcomes))
    assert metrics.ece == pytest.approx(expected_calibration_error(probabilities, outcomes, bins=2))
    assert metrics.sample_size == 4
    json.dumps(metrics.to_dict(), allow_nan=False)

    with pytest.raises(TrustValidationError, match="binary"):
        brier_score([0.5], [10**10000])
    with pytest.raises(TrustValidationError, match="frame"):
        action_probabilities(value=1.0, price=0.5, frame="neutral")


def test_trust_and_calibration_support_json_round_trips_and_iterators() -> None:
    posterior = BayesianTrustPosterior().update_many(
        (
            {"outcome": "honest_delivery"},
            {"outcome": "warranty_breached", "weight": 1.5},
        )
    )
    restored = BayesianTrustPosterior.from_dict(posterior.to_dict())

    assert restored == posterior
    assert brier_score((value for value in (0.2, 0.8)), (False, True)) == pytest.approx(0.04)
    assert calibration_metrics((value for value in (0.2, 0.8)), (False, True)).sample_size == 2


def test_posterior_deserialization_rejects_inconsistent_audit_fields() -> None:
    payload = BayesianTrustPosterior().update("warranty_breached").to_dict()
    payload["beta"] = 1.0
    with pytest.raises(TrustValidationError, match="inconsistent with observations"):
        BayesianTrustPosterior.from_dict(payload)

    payload = BayesianTrustPosterior().update("honest_delivery").to_dict()
    payload["mean"] = 0.01
    with pytest.raises(TrustValidationError, match="mean"):
        BayesianTrustPosterior.from_dict(payload)


def test_posterior_deserialization_wraps_failing_observation_iterators() -> None:
    class FailingObservations:
        def __iter__(self):
            raise RuntimeError("untrusted iterator failure")

    with pytest.raises(TrustValidationError, match="could not be decoded"):
        BayesianTrustPosterior.from_dict({"observations": FailingObservations()})

    class FailingItems:
        def __iter__(self):
            return self

        def __next__(self):
            raise RuntimeError("untrusted item failure")

    with pytest.raises(TrustValidationError, match="could not be decoded"):
        BayesianTrustPosterior.from_dict({"observations": FailingItems()})


def test_prospect_aliases_and_c_grade_urgency_are_directional() -> None:
    low_urgency = action_probabilities(value=1.0, price=0.8, grade="C", urgency=0.1)
    high_urgency = action_probabilities(value=1.0, price=0.8, grade="C", urgency=0.9)

    assert high_urgency["accept"] > low_urgency["accept"]
    assert prospect_value(-0.25, lambda_=3.0) < prospect_value(-0.25)
    assert prospect_willingness_to_pay(
        1.0, trust_score=BayesianTrustPosterior(alpha=9.0, beta=1.0)
    ) > prospect_willingness_to_pay(1.0, trust_score=0.5)
    posterior = BayesianTrustPosterior(alpha=9.0, beta=1.0)
    assert prospect_willingness_to_pay(1.0, trust_posterior=posterior) == pytest.approx(
        prospect_willingness_to_pay(1.0, trust_score=posterior)
    )


def test_trust_rejects_non_finite_evidence_and_invalid_calibration_size() -> None:
    with pytest.raises(TrustValidationError, match="total must be finite"):
        BayesianTrustPosterior(alpha=1e308, beta=1e308)
    with pytest.raises(TrustValidationError, match="update produced non-finite evidence"):
        BayesianTrustPosterior(betrayal_weight=1e308).update(
            "warranty_breached", weight=1e308
        )
    with pytest.raises(TrustValidationError, match="bins must be <="):
        expected_calibration_error([0.5], [True], bins=10001)
    with pytest.raises(TrustValidationError, match="brier must be <="):
        CalibrationMetrics(brier=2.0, ece=0.0, sample_size=1, bins=1)


def test_trust_rejects_non_iterable_observation_inputs_with_domain_errors() -> None:
    with pytest.raises(TrustValidationError, match="observations must be an iterable"):
        BayesianTrustPosterior(observations=None)
    with pytest.raises(TrustValidationError, match="observations must be iterable"):
        BayesianTrustPosterior().update_many(None)


def test_trust_constructor_wraps_failing_observation_iterators() -> None:
    class FailingObservations:
        def __iter__(self):
            raise RuntimeError("constructor iterator failure")

    with pytest.raises(TrustValidationError, match="observations iterator failed"):
        BayesianTrustPosterior(observations=FailingObservations())


def test_trust_softmax_wraps_integer_float_overflow() -> None:
    with pytest.raises(TrustValidationError, match="action logits must be finite"):
        trust_module._softmax({"accept": 10**10000})


def test_trust_softmax_wraps_failing_logit_mappings() -> None:
    class FailingLogits:
        def items(self):
            raise RuntimeError("logit mapping failure")

    with pytest.raises(TrustValidationError, match="action logits must be finite"):
        trust_module._softmax(FailingLogits())


def test_trust_softmax_rejects_unknown_or_missing_actions() -> None:
    with pytest.raises(TrustValidationError, match="contain every prospect action"):
        trust_module._softmax({"accept": 0.0})
    with pytest.raises(TrustValidationError, match="contain every prospect action"):
        trust_module._softmax(
            {"accept": 0.0, "counter_offer": 0.0, "reject": 0.0, "unknown": 0.0}
        )


def test_human30_bridge_response_remains_strict_json() -> None:
    response = run_bridge_request(
        {
            "protocol": BRIDGE_PROTOCOL,
            "version": 1,
            "operation": "cohort_round",
            "seed": 0,
            "environment": {"time_urgency": 0.4},
            "offer": {"value": 1.0, "price": 0.6},
        }
    )

    assert response["summary"]["cohort_size"] == 30
    json.dumps(response, allow_nan=False)
