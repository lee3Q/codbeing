from __future__ import annotations

import math

import pytest

from codbeing.bridge import (
    BRIDGE_PROTOCOL,
    BRIDGE_VERSION,
    BridgeProtocolError,
    Human30Cohort,
    run_bridge_request,
)
from codbeing.judgment import (
    JudgmentEnvironment,
    JudgmentPersona,
    JudgmentValidationError,
    Offer,
    simulate_judgment,
)
from codbeing.trust import expected_calibration_error


def _single_request(**overrides):
    request = {
        "protocol": BRIDGE_PROTOCOL,
        "version": BRIDGE_VERSION,
        "operation": "single_judgment",
        "environment": {},
    }
    request.update(overrides)
    return request


def test_bridge_rejects_boolean_protocol_version() -> None:
    with pytest.raises(BridgeProtocolError, match="unsupported bridge version"):
        run_bridge_request(_single_request(version=True))


@pytest.mark.parametrize(
    ("seed", "round_index"),
    ((10**5000, 0), (7, 10**5000)),
    ids=("huge-seed", "huge-round-index"),
)
def test_seeded_judgment_handles_large_integer_inputs(seed: int, round_index: int) -> None:
    result = simulate_judgment(
        JudgmentPersona(persona_id="large-seed"),
        JudgmentEnvironment(),
        Offer(),
        seed=seed,
        stochastic=True,
        round_index=round_index,
    )
    replay = simulate_judgment(
        JudgmentPersona(persona_id="large-seed"),
        JudgmentEnvironment(),
        Offer(),
        seed=seed,
        stochastic=True,
        round_index=round_index,
    )
    assert result.to_dict() == replay.to_dict()
    assert all(math.isfinite(value) for value in result.action_scores.values())


def test_cohort_seed_derivation_handles_large_integer_inputs() -> None:
    cohort = Human30Cohort.create(seed=10**5000)
    results = cohort.round(JudgmentEnvironment(), Offer())
    assert len(results) == 30


def test_high_bin_calibration_is_finite_and_bounded() -> None:
    probabilities = tuple(index / 10_000 for index in range(10_001))
    outcomes = tuple(index % 2 for index in range(10_001))
    error = expected_calibration_error(probabilities, outcomes, bins=10_000)
    assert math.isfinite(error)
    assert 0.0 <= error <= 1.0


def test_bad_seed_types_keep_validation_error_boundary() -> None:
    with pytest.raises(JudgmentValidationError, match="seed must be an integer"):
        simulate_judgment(JudgmentPersona(), JudgmentEnvironment(), seed=True)


def test_bridge_rejects_cohort_summary_overflow_before_serialization() -> None:
    personas = [
        {"persona_id": f"large-{index}", "base_willingness_to_pay": 1e154}
        for index in range(30)
    ]
    request = _single_request(
        operation="cohort_round",
        offer={"value": 1e154, "price": 0.0},
        personas=personas,
    )
    with pytest.raises(BridgeProtocolError, match="summary metrics must be finite"):
        run_bridge_request(request)
