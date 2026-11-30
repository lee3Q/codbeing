from __future__ import annotations

import json
import math

import pytest

from codbeing import BayesianTrustPosterior, TrustValidationError
from codbeing.bridge import Human30Cohort
from codbeing.trust import action_probabilities, prospect_willingness_to_pay


def test_large_finite_posterior_keeps_variance_json_finite() -> None:
    posterior = BayesianTrustPosterior(alpha=1e307, beta=1e307)

    assert math.isfinite(posterior.variance)
    json.dumps(posterior.to_dict(), allow_nan=False)


def test_prospect_outputs_fail_closed_on_derived_float_overflow() -> None:
    with pytest.raises(TrustValidationError, match="willingness_to_pay must be finite"):
        prospect_willingness_to_pay(1.72e308, trust_score=1.0, urgency=1.0, scarcity=1.0)

    with pytest.raises(TrustValidationError, match="action logits must be finite"):
        action_probabilities(value=1.72e308, price=0.0, diminishing_sensitivity=1.0)


def test_cohort_round_rolls_back_memory_when_decision_fails() -> None:
    cohort = Human30Cohort.create(seed=1)
    before = cohort.to_dict()["memories"]

    def fail(*args, **kwargs):
        raise RuntimeError("injected decision failure")

    cohort._kernels[1].decide = fail
    with pytest.raises(RuntimeError, match="injected decision failure"):
        cohort.round({}, observations=[{"persona_id": "human30-01", "promise_broken": True}])

    assert cohort.to_dict()["memories"] == before
