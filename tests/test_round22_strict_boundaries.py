from __future__ import annotations

import pytest

from codbeing.bridge import (
    BRIDGE_PROTOCOL,
    BridgeProtocolError,
    Human30Cohort,
    run_bridge_request,
)
from codbeing.judgment import (
    CounterfactualSensitivityEngine,
    JudgmentEnvironment,
    JudgmentPersona,
    JudgmentValidationError,
)


class ExplodingMapping(dict):
    def __iter__(self):
        raise RuntimeError("untrusted mapping iteration failed")


class ExplodingIterator:
    def __iter__(self):
        return self

    def __next__(self):
        raise RuntimeError("untrusted sweep iterator failed")


def test_sweep_wraps_iterator_failures_at_the_validation_boundary() -> None:
    with pytest.raises(JudgmentValidationError, match="values iterator failed"):
        CounterfactualSensitivityEngine().sweep(
            JudgmentPersona(),
            JudgmentEnvironment(),
            "time_urgency",
            ExplodingIterator(),
        )


def test_bridge_wraps_json_mapping_failures_as_protocol_errors() -> None:
    with pytest.raises(BridgeProtocolError, match="invalid judgment request"):
        run_bridge_request(
            {
                "protocol": BRIDGE_PROTOCOL,
                "version": 1,
                "operation": "single_judgment",
                "environment": ExplodingMapping(),
            }
        )


def test_cohort_creation_wraps_persona_mapping_failures() -> None:
    personas = (ExplodingMapping(persona_id=f"persona-{index}") for index in range(30))
    with pytest.raises(BridgeProtocolError, match="invalid persona"):
        Human30Cohort.create(personas=tuple(personas))
