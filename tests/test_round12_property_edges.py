from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pytest

from codbeing.bridge import BRIDGE_PROTOCOL, BridgeProtocolError, run_bridge_request
from codbeing.judgment import (
    DECISIONS,
    ConditionDependentJudgmentEngine,
    CounterfactualSensitivityEngine,
    JudgmentEnvironment,
    JudgmentPersona,
    JudgmentResult,
)
from codbeing.prospective import ProspectiveJournal


def _result(persona_id: str, decision: str) -> JudgmentResult:
    scores = {name: float(name == decision) for name in DECISIONS}
    return JudgmentResult(
        persona_id=persona_id,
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


def test_counterfactual_sweep_keeps_intermediate_transitions_when_endpoints_match() -> None:
    class HiddenTransitionEngine:
        def simulate(self, persona, environment, offer, **kwargs):
            value = environment.budget_scarcity
            decision = "accept" if value < 0.3 or value >= 0.7 else "verify_first"
            return _result(persona.persona_id, decision)

    sweep = CounterfactualSensitivityEngine(HiddenTransitionEngine()).sweep(
        JudgmentPersona(persona_id="hidden-transition"),
        JudgmentEnvironment(),
        "budget_scarcity",
        [0.0, 1.0],
    )

    assert [(point.decision_before, point.decision_after) for point in sweep.tipping_points] == [
        ("accept", "verify_first"),
        ("verify_first", "accept"),
    ]


def test_counterfactual_sweep_probes_both_sides_of_a_matching_midpoint() -> None:
    class RightSideTransitionEngine:
        def simulate(self, persona, environment, offer, **kwargs):
            value = environment.budget_scarcity
            decision = "accept" if value < 0.6 or value >= 0.9 else "verify_first"
            return _result(persona.persona_id, decision)

    sweep = CounterfactualSensitivityEngine(RightSideTransitionEngine()).sweep(
        JudgmentPersona(persona_id="right-side-transition"),
        JudgmentEnvironment(),
        "budget_scarcity",
        [0.0, 1.0],
    )

    assert [(point.decision_before, point.decision_after) for point in sweep.tipping_points] == [
        ("accept", "verify_first"),
        ("verify_first", "accept"),
    ]


def test_counterfactual_refinement_keeps_grid_value_separate_from_boundary() -> None:
    sweep = CounterfactualSensitivityEngine().sweep(
        JudgmentPersona(persona_id="grid-value"),
        JudgmentEnvironment(),
        "information_asymmetry",
        [0.0, 1.0],
    )

    assert sweep.tipping_points
    tipping = sweep.tipping_points[0]
    assert tipping.discrete_value == 1.0
    assert tipping.boundary_value != tipping.discrete_value


def test_prospective_journal_rejects_duplicate_event_keys_and_torn_tail(tmp_path) -> None:
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.directory.mkdir()
    events = journal.directory / "events.jsonl"
    events.write_text(
        '{"sequence":1,"sequence":1,"previous_hash":"%s","kind":"prediction_issued",'
        '"recorded_at":"2026-09-24T01:00:00+00:00","files":{}}\n' % ("0" * 64),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate JSON object key"):
        journal.verify()

    events.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete prospective event tail"):
        journal.verify()


def test_prospective_journal_rejects_symlinked_event_log(tmp_path) -> None:
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.directory.mkdir()
    target = tmp_path / "events-outside.jsonl"
    target.write_text("", encoding="utf-8")
    (journal.directory / "events.jsonl").symlink_to(target)

    with pytest.raises(ValueError, match="events path must not be a symlink"):
        journal.record_actual("action", "reason")


def test_prospective_journal_rejects_symlinked_evidence_after_issue(tmp_path) -> None:
    root = Path(__file__).parents[1] / "examples" / "synthetic-cycle"
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.issue(
        json.loads((root / "decisions.json").read_text()),
        json.loads((root / "scenario.json").read_text()),
    )
    outside = tmp_path / "outside-records.json"
    outside.write_text((journal.directory / "records.json").read_text(), encoding="utf-8")
    (journal.directory / "records.json").unlink()
    (journal.directory / "records.json").symlink_to(outside)

    with pytest.raises(ValueError, match="evidence file must not be a symlink"):
        journal.verify()


def test_bridge_rejects_oversized_and_unencodable_direct_requests() -> None:
    request = {
        "protocol": BRIDGE_PROTOCOL,
        "version": 1,
        "operation": "single_judgment",
        "environment": {},
        "cohort_id": "x" * (1_048_576 + 1),
    }
    with pytest.raises(BridgeProtocolError, match="exceeds the 1 MiB limit"):
        run_bridge_request(request)

    request["cohort_id"] = "\ud800"
    with pytest.raises(BridgeProtocolError, match="JSON-compatible"):
        run_bridge_request(request)


def test_randomized_judgment_outputs_preserve_finite_probability_invariants() -> None:
    rng = random.Random(20261201)
    fields = (
        "budget_scarcity",
        "time_urgency",
        "information_asymmetry",
        "certificate_verified",
        "lock_transparency",
        "counterparty_reputation",
        "broken_promise_memory",
        "defect_memory",
        "gain_framing",
        "loss_framing",
        "social_proof",
    )
    persona_fields = (
        "risk_aversion",
        "scarcity_sensitivity",
        "urgency_sensitivity",
        "information_sensitivity",
        "reputation_sensitivity",
        "framing_sensitivity",
        "social_proof_sensitivity",
        "counter_offer_propensity",
        "verification_propensity",
        "defer_propensity",
        "stochastic_noise",
    )
    for index in range(32):
        persona = JudgmentPersona(
            persona_id=f"fuzz-{index}",
            base_willingness_to_pay=rng.uniform(0.01, 3.0),
            base_trust_threshold=rng.random(),
            **{field: rng.random() for field in persona_fields},
        )
        environment = JudgmentEnvironment(**{field: rng.random() for field in fields})
        result = ConditionDependentJudgmentEngine().simulate(
            persona,
            environment,
            {
                "price": rng.uniform(0.0, 3.0),
                "value": rng.uniform(0.01, 3.0),
                "verification_cost": rng.random(),
                "reversibility": rng.random(),
            },
            seed=rng.randrange(2**63),
            stochastic=True,
            round_index=index,
        )
        assert result.decision in DECISIONS
        assert all(math.isfinite(value) for value in result.action_scores.values())
        assert all(0.0 <= value <= 1.0 for value in result.action_probabilities.values())
        assert sum(result.action_probabilities.values()) == pytest.approx(1.0)
