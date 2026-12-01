from __future__ import annotations

import itertools
import math

import pytest
import codbeing.judgment as judgment_module

from codbeing import (
    DECISIONS,
    ConditionDependentJudgmentEngine,
    CounterfactualSensitivityEngine,
    JudgmentEnvironment,
    IndividualJudgmentKernel,
    JudgmentPersona,
    JudgmentResult,
    JudgmentValidationError,
    Offer,
    simulate_judgment,
    sweep_counterfactuals,
)


def test_deterministic_and_seeded_stochastic_runs_are_reproducible() -> None:
    persona = JudgmentPersona(persona_id="p-1")
    environment = JudgmentEnvironment(information_asymmetry=0.7, time_urgency=0.3)
    offer = Offer(price=0.7, value=1.0, verification_cost=0.4)

    first = simulate_judgment(persona, environment, offer, seed=123)
    second = simulate_judgment(persona, environment, offer, seed=123)
    assert first.to_dict() == second.to_dict()
    assert first.seed == 123
    assert math.isclose(sum(first.action_probabilities.values()), 1.0)
    assert set(first.action_probabilities) == set(DECISIONS)

    stochastic_first = simulate_judgment(persona, environment, offer, seed=123, stochastic=True)
    stochastic_second = simulate_judgment(persona, environment, offer, seed=123, stochastic=True)
    stochastic_other = simulate_judgment(persona, environment, offer, seed=124, stochastic=True)
    assert stochastic_first.to_dict() == stochastic_second.to_dict()
    assert stochastic_first.seed == 123
    assert stochastic_first.action_scores != stochastic_other.action_scores


def test_environment_signals_change_wtp_trust_and_threshold() -> None:
    persona = JudgmentPersona(persona_id="p-2")
    offer = Offer(price=0.6, value=1.0)
    baseline = simulate_judgment(persona, JudgmentEnvironment(), offer)
    scarce = simulate_judgment(persona, JudgmentEnvironment(budget_scarcity=1.0), offer)
    urgent = simulate_judgment(persona, JudgmentEnvironment(time_urgency=1.0), offer)
    opaque = simulate_judgment(persona, JudgmentEnvironment(information_asymmetry=1.0), offer)
    verified = simulate_judgment(
        persona,
        JudgmentEnvironment(
            information_asymmetry=1.0,
            certificate_verified=1.0,
            lock_transparency=1.0,
        ),
        offer,
    )
    damaged = simulate_judgment(
        persona,
        JudgmentEnvironment(
            counterparty_reputation=0.0,
            broken_promise_memory=1.0,
            defect_memory=1.0,
        ),
        offer,
    )

    assert scarce.willingness_to_pay < baseline.willingness_to_pay
    assert urgent.willingness_to_pay > baseline.willingness_to_pay
    assert opaque.uncertainty > baseline.uncertainty
    assert verified.trust_score > opaque.trust_score
    assert damaged.trust_score < baseline.trust_score
    assert damaged.trust_threshold > baseline.trust_threshold
    assert {factor["signal"] for factor in opaque.causal_factors} >= {
        "information_asymmetry",
        "verified_certificate_and_transparent_lock",
        "reputation_and_broken_promise_memory",
    }


@pytest.mark.parametrize(
    ("environment", "offer", "expected"),
    [
        (JudgmentEnvironment(), Offer(price=0.0), "accept"),
        (JudgmentEnvironment(counterparty_reputation=0.0, gain_framing=0.0, loss_framing=0.0, social_proof=0.0), Offer(price=0.5), "reject"),
        (JudgmentEnvironment(budget_scarcity=1.0, certificate_verified=1.0, lock_transparency=1.0, gain_framing=0.0, loss_framing=0.0, social_proof=0.0), Offer(price=1.0), "counter_offer"),
        (JudgmentEnvironment(counterparty_reputation=1.0, gain_framing=1.0, loss_framing=0.0, social_proof=0.0), Offer(price=1.0, verification_cost=1.0), "defer"),
        (JudgmentEnvironment(counterparty_reputation=0.0, gain_framing=0.0, loss_framing=0.0, social_proof=0.0), Offer(price=0.5, verification_cost=1.0), "verify_first"),
        (JudgmentEnvironment(counterparty_reputation=0.0, defect_memory=1.0, gain_framing=0.0, loss_framing=0.0, social_proof=1.0), Offer(price=0.5), "churn"),
    ],
)
def test_action_space_has_explicit_reachable_decisions(environment, offer, expected) -> None:
    result = simulate_judgment(JudgmentPersona(persona_id="reachable"), environment, offer)
    assert result.decision == expected


def test_counterfactual_sweep_finds_refined_boundary_and_explanation() -> None:
    persona = JudgmentPersona(persona_id="sweep")
    sweep = CounterfactualSensitivityEngine().sweep(
        persona,
        JudgmentEnvironment(),
        "information_asymmetry",
        [0.0, 0.25, 0.5, 0.75, 1.0],
        Offer(price=0.5, verification_cost=0.2),
    )

    assert [point.value for point in sweep.points] == [0.0, 0.25, 0.5, 0.75, 1.0]
    assert sweep.points[0].decision == "accept"
    assert sweep.points[-1].decision == "verify_first"
    assert sweep.tipping_points
    tipping = sweep.tipping_points[0]
    assert tipping.variable == "information_asymmetry"
    assert tipping.lower_value < tipping.boundary_value <= tipping.upper_value
    assert tipping.decision_before != tipping.decision_after
    assert "information_asymmetry" in tipping.causal_explanation

    convenience = sweep_counterfactuals(
        persona, JudgmentEnvironment(), "time_urgency", [0.0, 1.0], Offer(price=0.8)
    )
    assert convenience.variable == "time_urgency"


def test_counterfactual_sweep_reports_intermediate_decision_transitions() -> None:
    class OscillatingEngine:
        def simulate(self, persona, environment, offer, **kwargs):
            value = environment.budget_scarcity
            decision = "accept" if value < 0.4 else "verify_first" if value < 0.7 else "defer"
            scores = {name: float(name == decision) for name in DECISIONS}
            return JudgmentResult(
                persona_id=persona.persona_id,
                decision=decision,
                willingness_to_pay=1.0,
                trust_score=0.5,
                trust_threshold=0.5,
                utility_margin=0.0,
                uncertainty=0.0,
                action_scores=scores,
                action_probabilities=scores,
                causal_factors=(),
                causal_explanation=decision,
                stochastic=False,
                seed=None,
            )

    sweep = CounterfactualSensitivityEngine(OscillatingEngine()).sweep(
        JudgmentPersona(persona_id="oscillating"),
        JudgmentEnvironment(),
        "budget_scarcity",
        [0.0, 1.0],
    )
    assert [(point.decision_before, point.decision_after) for point in sweep.tipping_points] == [
        ("accept", "verify_first"),
        ("verify_first", "defer"),
    ]
    assert all(point.lower_value < point.boundary_value <= point.upper_value for point in sweep.tipping_points)


def test_sweep_refinement_budget_is_shared_across_grid_intervals(monkeypatch) -> None:
    class TwoTransitionEngine:
        def simulate(self, persona, environment, offer, **kwargs):
            value = environment.budget_scarcity
            decision = "accept" if value < 0.4 else "verify_first" if value < 0.7 else "defer"
            scores = {name: float(name == decision) for name in DECISIONS}
            return JudgmentResult(
                persona_id=persona.persona_id, decision=decision,
                willingness_to_pay=1.0, trust_score=0.5, trust_threshold=0.5,
                utility_margin=0.0, uncertainty=0.0, action_scores=scores,
                action_probabilities=scores, causal_factors=(),
                causal_explanation=decision, stochastic=False, seed=None,
            )

    monkeypatch.setattr(judgment_module, "_MAX_SWEEP_REFINEMENT_EVALUATIONS", 1)
    with pytest.raises(JudgmentValidationError, match="evaluation limit"):
        CounterfactualSensitivityEngine(TwoTransitionEngine()).sweep(
            JudgmentPersona(persona_id="budget"), JudgmentEnvironment(),
            "budget_scarcity", [0.0, 0.5, 1.0], tolerance=0.3,
        )


def test_sweep_validates_values_and_environment_fields() -> None:
    engine = CounterfactualSensitivityEngine()
    persona = JudgmentPersona(persona_id="validation")
    environment = JudgmentEnvironment()
    with pytest.raises(JudgmentValidationError, match="unknown sweep variable"):
        engine.sweep(persona, environment, "missing", [0.0, 1.0])
    with pytest.raises(JudgmentValidationError, match="variable must be a string"):
        engine.sweep(persona, environment, 1, [0.0, 1.0])
    with pytest.raises(JudgmentValidationError, match="at least two"):
        engine.sweep(persona, environment, "time_urgency", [0.5])
    with pytest.raises(JudgmentValidationError, match="values must be iterable"):
        engine.sweep(persona, environment, "time_urgency", None)
    with pytest.raises(JudgmentValidationError, match="no more than 10000"):
        engine.sweep(persona, environment, "time_urgency", itertools.cycle((0.0, 1.0)))
    with pytest.raises(JudgmentValidationError, match="finite"):
        engine.sweep(persona, environment, "time_urgency", [0.0, 1.0], tolerance=math.inf)
    with pytest.raises(JudgmentValidationError, match="information_asymmetry"):
        JudgmentEnvironment(information_asymmetry=True)
    with pytest.raises(JudgmentValidationError, match="finite"):
        Offer(price=10**10000)


def test_aliases_and_mapping_inputs_are_supported() -> None:
    engine = ConditionDependentJudgmentEngine(seed=7)
    result = engine.evaluate(
        {"persona_id": "mapping", "base_willingness_to_pay": 2.0},
        {"social_proof": 1.0, "gain_framing": 1.0},
        {"price": 0.5, "value": 1.0},
    )
    assert result.persona_id == "mapping"
    assert result.model_version


def test_individual_kernel_alias_is_stateful() -> None:
    kernel = IndividualJudgmentKernel(JudgmentPersona(persona_id="individual"))
    kernel.observe_counterparty(promise_broken=True)
    result = kernel.decide(JudgmentEnvironment(), Offer(price=0.5))
    assert result.persona_id == "individual"
    assert kernel.broken_promise_memory > 0


def test_mapping_inputs_reject_unknown_nested_fields() -> None:
    with pytest.raises(JudgmentValidationError, match="unknown field"):
        ConditionDependentJudgmentEngine().simulate(
            {"persona_id": "typo", "base_trust_thresold": 0.9},
            {},
            {"price": 0.5, "prize": 1.0},
        )


def test_derived_numeric_overflow_is_reported_as_input_validation() -> None:
    with pytest.raises(JudgmentValidationError, match="willingness_to_pay must be finite"):
        simulate_judgment(
            JudgmentPersona(base_willingness_to_pay=1e308),
            JudgmentEnvironment(),
            Offer(value=1e308),
        )
