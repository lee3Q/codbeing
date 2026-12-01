"""Local tools for evidence-based DecisionTrace analysis."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .judgment import (
        DECISIONS,
        MODEL_VERSION,
        ConditionDependentJudgmentEngine,
        ConditionState,
        CounterfactualSensitivityEngine,
        Decision,
        IndividualJudgmentKernel,
        JudgmentEngine,
        JudgmentEnvironment,
        JudgmentKernel,
        JudgmentPersona,
        JudgmentResult,
        JudgmentValidationError,
        Offer,
        Persona,
        SensitivityPoint,
        SensitivitySweep,
        TippingPoint,
        simulate_judgment,
        sweep_counterfactuals,
    )
    from .bridge import (
        BRIDGE_PROTOCOL,
        BRIDGE_SCHEMA,
        BRIDGE_VERSION,
        BridgeProtocolError,
        HUMAN30_BRIDGE_SCHEMA,
        HUMAN30_SIZE,
        Human30Cohort,
        default_human30_personas,
        encode_bridge_response,
        load_bridge_request,
        make_bridge_http_server,
        run_bridge_request,
        serve_bridge_http,
    )
    from .benchmarks import (
        BENCHMARK_VERSION,
        DEFAULT_BENCHMARK_SEED,
        run_empirical_benchmarks,
        validate_empirical_benchmarks,
    )
    from .trust import (
        BayesianTrustPosterior,
        CalibrationMetrics,
        PROSPECT_ACTIONS,
        ProspectParameters,
        ProspectTheoryParameters,
        TRUST_OUTCOMES,
        TrustObservation,
        TrustPosterior,
        TrustValidationError,
        action_probabilities,
        bayesian_trust_update,
        brier_score,
        calibration_metrics,
        calibration_report,
        expected_calibration_error,
        prospect_action_probabilities,
        prospect_utility,
        prospect_value,
        prospect_willingness_to_pay,
        reference_dependent_utility,
        update_trust,
        update_trust_posterior,
        willingness_to_pay,
    )


_JUDGMENT_EXPORTS = {
    "DECISIONS",
    "MODEL_VERSION",
    "ConditionDependentJudgmentEngine",
    "ConditionState",
    "CounterfactualSensitivityEngine",
    "Decision",
    "IndividualJudgmentKernel",
    "JudgmentEngine",
    "JudgmentEnvironment",
    "JudgmentKernel",
    "JudgmentPersona",
    "JudgmentResult",
    "JudgmentValidationError",
    "Offer",
    "Persona",
    "SensitivityPoint",
    "SensitivitySweep",
    "TippingPoint",
    "simulate_judgment",
    "sweep_counterfactuals",
}

_BRIDGE_EXPORTS = {
    "BRIDGE_PROTOCOL",
    "BRIDGE_SCHEMA",
    "BRIDGE_VERSION",
    "BridgeProtocolError",
    "HUMAN30_BRIDGE_SCHEMA",
    "HUMAN30_SIZE",
    "Human30Cohort",
    "default_human30_personas",
    "encode_bridge_response",
    "load_bridge_request",
    "make_bridge_http_server",
    "run_bridge_request",
    "serve_bridge_http",
}

_BENCHMARK_EXPORTS = {
    "BENCHMARK_VERSION",
    "DEFAULT_BENCHMARK_SEED",
    "run_empirical_benchmarks",
    "validate_empirical_benchmarks",
}

_TRUST_EXPORTS = {
    "BayesianTrustPosterior",
    "CalibrationMetrics",
    "PROSPECT_ACTIONS",
    "ProspectParameters",
    "ProspectTheoryParameters",
    "TRUST_OUTCOMES",
    "TrustObservation",
    "TrustPosterior",
    "TrustValidationError",
    "action_probabilities",
    "bayesian_trust_update",
    "brier_score",
    "calibration_metrics",
    "calibration_report",
    "expected_calibration_error",
    "prospect_action_probabilities",
    "prospect_utility",
    "prospect_value",
    "prospect_willingness_to_pay",
    "reference_dependent_utility",
    "update_trust",
    "update_trust_posterior",
    "willingness_to_pay",
}


def __getattr__(name: str) -> Any:
    if name in _JUDGMENT_EXPORTS:
        from . import judgment

        value = getattr(judgment, name)
        globals()[name] = value
        return value
    if name in _BRIDGE_EXPORTS:
        from . import bridge

        value = getattr(bridge, name)
        globals()[name] = value
        return value
    if name in _BENCHMARK_EXPORTS:
        from . import benchmarks

        value = getattr(benchmarks, name)
        globals()[name] = value
        return value
    if name in _TRUST_EXPORTS:
        from . import trust

        value = getattr(trust, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = sorted(_JUDGMENT_EXPORTS | _BRIDGE_EXPORTS | _BENCHMARK_EXPORTS | _TRUST_EXPORTS)

