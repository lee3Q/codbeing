"""Condition-dependent individual judgment simulation.

The module is deliberately self-contained.  It models a bounded persona and an
explicit environment vector, then exposes both deterministic and seeded
stochastic evaluation.  The model is a simulation instrument.  Its outputs are
structured hypotheses and do not claim to measure a real person's traits.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
import hashlib
import math
import random
from typing import Any, Iterable, Literal, Mapping


DECISIONS = (
    "accept",
    "reject",
    "counter_offer",
    "defer",
    "verify_first",
    "churn",
)
Decision = Literal[
    "accept",
    "reject",
    "counter_offer",
    "defer",
    "verify_first",
    "churn",
]

MODEL_VERSION = "codbeing-condition-judgment-v1"
_EPSILON = 1e-12
_MAX_SWEEP_VALUES = 10_000
_MAX_SWEEP_REFINEMENT_EVALUATIONS = 4096


class JudgmentValidationError(ValueError):
    """Raised when a judgment model input is outside its declared bounds."""


def _number(value: Any, field_name: str, *, minimum: float | None = None,
            maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise JudgmentValidationError(f"{field_name} must be a finite number")
    try:
        result = float(value)
    except OverflowError as error:
        raise JudgmentValidationError(f"{field_name} must be a finite number") from error
    if not math.isfinite(result):
        raise JudgmentValidationError(f"{field_name} must be a finite number")
    if minimum is not None and result < minimum:
        raise JudgmentValidationError(f"{field_name} must be >= {minimum}")
    if maximum is not None and result > maximum:
        raise JudgmentValidationError(f"{field_name} must be <= {maximum}")
    return result


def _unit(value: Any, field_name: str) -> float:
    return _number(value, field_name, minimum=0.0, maximum=1.0)


def _text(value: Any, field_name: str, *, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise JudgmentValidationError(f"{field_name} must be a non-empty string")
    return value


def _mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise JudgmentValidationError(f"{field_name} must be an object")
    return value


def _unknown_fields(data: Mapping[Any, Any], accepted: set[str], field_name: str) -> None:
    try:
        unknown = [key for key in data if key not in accepted]
    except Exception as error:
        raise JudgmentValidationError(f"{field_name} could not be decoded") from error
    if unknown:
        rendered = ", ".join(repr(key) for key in unknown)
        raise JudgmentValidationError(f"{field_name} contains unknown field(s): {rendered}")


def _clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return min(maximum, max(minimum, value))


def _finite(value: float, field_name: str) -> float:
    if not math.isfinite(value):
        raise JudgmentValidationError(f"{field_name} must be finite for the supplied inputs")
    return value


def _seed_bytes(value: int) -> bytes:
    """Encode an integer seed without relying on its decimal string length."""
    magnitude = abs(value)
    byte_length = max(1, (magnitude.bit_length() + 7) // 8)
    sign = b"-" if value < 0 else b"+"
    return sign + magnitude.to_bytes(byte_length, "big")


@dataclass(frozen=True)
class JudgmentPersona:
    """A bounded individual kernel configuration.

    Sensitivities are unit-scale coefficients.  ``base_willingness_to_pay`` is
    expressed in the same units as :class:`Offer.price`.
    """

    persona_id: str = "persona"
    base_willingness_to_pay: float = 1.0
    base_trust_threshold: float = 0.5
    risk_aversion: float = 0.5
    scarcity_sensitivity: float = 0.5
    urgency_sensitivity: float = 0.5
    information_sensitivity: float = 0.5
    reputation_sensitivity: float = 0.5
    framing_sensitivity: float = 0.5
    social_proof_sensitivity: float = 0.5
    counter_offer_propensity: float = 0.4
    verification_propensity: float = 0.6
    defer_propensity: float = 0.4
    stochastic_noise: float = 0.05

    def __post_init__(self) -> None:
        persona_id = _text(self.persona_id, "persona_id")
        object.__setattr__(self, "persona_id", persona_id)
        object.__setattr__(
            self,
            "base_willingness_to_pay",
            _number(self.base_willingness_to_pay, "base_willingness_to_pay", minimum=_EPSILON),
        )
        object.__setattr__(
            self,
            "base_trust_threshold",
            _unit(self.base_trust_threshold, "base_trust_threshold"),
        )
        for name in (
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
        ):
            object.__setattr__(self, name, _unit(getattr(self, name), name))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | "JudgmentPersona") -> "JudgmentPersona":
        if isinstance(value, cls):
            return value
        data = _mapping(value, "persona")
        accepted = {field.name for field in fields(cls)}
        _unknown_fields(data, accepted, "persona")
        return cls(**{key: data[key] for key in accepted if key in data})

    def to_dict(self) -> dict[str, Any]:
        return {field.name: getattr(self, field.name) for field in fields(self)}


@dataclass(frozen=True)
class JudgmentEnvironment:
    """Environmental state presented to one individual kernel.

    Every signal is unit-scaled.  A higher ``information_asymmetry`` means the
    counterparty's claim is harder to verify.  ``certificate_verified`` and
    ``lock_transparency`` reduce that uncertainty.  ``expiry_urgency`` is an
    optional alias-like signal that is combined with ``time_urgency`` by taking
    the stronger urgency.
    """

    budget_scarcity: float = 0.0
    time_urgency: float = 0.0
    expiry_urgency: float | None = None
    information_asymmetry: float = 0.0
    certificate_verified: float = 0.0
    lock_transparency: float = 0.0
    counterparty_reputation: float = 0.5
    broken_promise_memory: float = 0.0
    defect_memory: float = 0.0
    gain_framing: float = 0.5
    loss_framing: float = 0.5
    social_proof: float = 0.5

    def __post_init__(self) -> None:
        for name in (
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
        ):
            object.__setattr__(self, name, _unit(getattr(self, name), name))
        if self.expiry_urgency is not None:
            object.__setattr__(self, "expiry_urgency", _unit(self.expiry_urgency, "expiry_urgency"))

    @property
    def effective_urgency(self) -> float:
        if self.expiry_urgency is None:
            return self.time_urgency
        return max(self.time_urgency, self.expiry_urgency)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | "JudgmentEnvironment") -> "JudgmentEnvironment":
        if isinstance(value, cls):
            return value
        data = _mapping(value, "environment")
        accepted = {field.name for field in fields(cls)}
        _unknown_fields(data, accepted, "environment")
        return cls(**{key: data[key] for key in accepted if key in data})

    def to_dict(self) -> dict[str, Any]:
        return {field.name: getattr(self, field.name) for field in fields(self) if getattr(self, field.name) is not None}


@dataclass(frozen=True)
class Offer:
    """The economic object being considered by the persona."""

    price: float = 0.5
    value: float = 1.0
    reference_price: float | None = None
    verification_cost: float = 0.0
    reversibility: float = 0.5
    label: str = "offer"

    def __post_init__(self) -> None:
        object.__setattr__(self, "price", _number(self.price, "price", minimum=0.0))
        object.__setattr__(self, "value", _number(self.value, "value", minimum=_EPSILON))
        if self.reference_price is not None:
            object.__setattr__(self, "reference_price", _number(self.reference_price, "reference_price", minimum=0.0))
        object.__setattr__(self, "verification_cost", _number(self.verification_cost, "verification_cost", minimum=0.0))
        object.__setattr__(self, "reversibility", _unit(self.reversibility, "reversibility"))
        object.__setattr__(self, "label", _text(self.label, "label"))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | "Offer" | None) -> "Offer":
        if value is None:
            return cls()
        if isinstance(value, cls):
            return value
        data = _mapping(value, "offer")
        accepted = {field.name for field in fields(cls)}
        _unknown_fields(data, accepted, "offer")
        return cls(**{key: data[key] for key in accepted if key in data})

    def to_dict(self) -> dict[str, Any]:
        return {field.name: getattr(self, field.name) for field in fields(self)}


@dataclass(frozen=True)
class JudgmentResult:
    persona_id: str
    decision: Decision
    willingness_to_pay: float
    trust_score: float
    trust_threshold: float
    utility_margin: float
    uncertainty: float
    action_scores: dict[str, float]
    action_probabilities: dict[str, float]
    causal_factors: tuple[dict[str, Any], ...]
    causal_explanation: str
    stochastic: bool
    seed: int | None
    round_index: int = 0
    model_version: str = MODEL_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "decision": self.decision,
            "willingness_to_pay": self.willingness_to_pay,
            "trust_score": self.trust_score,
            "trust_threshold": self.trust_threshold,
            "utility_margin": self.utility_margin,
            "uncertainty": self.uncertainty,
            "action_scores": dict(self.action_scores),
            "action_probabilities": dict(self.action_probabilities),
            "causal_factors": [dict(factor) for factor in self.causal_factors],
            "causal_explanation": self.causal_explanation,
            "stochastic": self.stochastic,
            "seed": self.seed,
            "round_index": self.round_index,
            "model_version": self.model_version,
        }


def _softmax(scores: Mapping[str, float], temperature: float = 0.55) -> dict[str, float]:
    try:
        temperature = _number(temperature, "temperature", minimum=_EPSILON)
        numeric_scores = {key: _number(value, f"action score {key}") for key, value in scores.items()}
    except (JudgmentValidationError, TypeError, ValueError) as error:
        raise JudgmentValidationError("action scores and temperature must be finite") from error
    if set(numeric_scores) != set(DECISIONS):
        raise JudgmentValidationError("action scores must contain every decision")
    if not numeric_scores:
        raise JudgmentValidationError("action scores must be finite")
    maximum = max(numeric_scores.values())
    try:
        exponentials = {
            key: math.exp((value - maximum) / temperature)
            for key, value in numeric_scores.items()
        }
    except (OverflowError, ValueError) as error:
        raise JudgmentValidationError("action scores are outside the softmax domain") from error
    total = sum(exponentials.values())
    if not math.isfinite(total) or total <= 0.0:
        raise JudgmentValidationError("action score softmax total must be finite and positive")
    probabilities = {key: exponentials[key] / total for key in DECISIONS}
    if any(not math.isfinite(value) for value in probabilities.values()):
        raise JudgmentValidationError("action score probabilities must be finite")
    return probabilities


def _stable_seed(seed: int | None, persona_id: str, round_index: int) -> int | None:
    if seed is None:
        return None
    material = b"\x00".join(
        (_seed_bytes(seed), persona_id.encode("utf-8"), _seed_bytes(round_index))
    )
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


class ConditionDependentJudgmentEngine:
    """Evaluate a persona against an explicit condition vector."""

    def __init__(self, *, stochastic: bool = False, seed: int | None = None) -> None:
        if not isinstance(stochastic, bool):
            raise JudgmentValidationError("stochastic must be boolean")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise JudgmentValidationError("seed must be an integer or null")
        self.stochastic = bool(stochastic)
        self.seed = seed

    def simulate(
        self,
        persona: JudgmentPersona | Mapping[str, Any],
        environment: JudgmentEnvironment | Mapping[str, Any],
        offer: Offer | Mapping[str, Any] | None = None,
        *,
        seed: int | None = None,
        stochastic: bool | None = None,
        round_index: int = 0,
    ) -> JudgmentResult:
        persona_obj = JudgmentPersona.from_dict(persona)
        environment_obj = JudgmentEnvironment.from_dict(environment)
        offer_obj = Offer.from_dict(offer)
        if isinstance(round_index, bool) or not isinstance(round_index, int) or round_index < 0:
            raise JudgmentValidationError("round_index must be a non-negative integer")
        use_stochastic = self.stochastic if stochastic is None else stochastic
        if not isinstance(use_stochastic, bool):
            raise JudgmentValidationError("stochastic must be boolean")
        selected_seed = self.seed if seed is None else seed
        if selected_seed is not None and (isinstance(selected_seed, bool) or not isinstance(selected_seed, int)):
            raise JudgmentValidationError("seed must be an integer or null")
        local_seed = _stable_seed(selected_seed, persona_obj.persona_id, round_index)
        rng = random.Random(local_seed)

        urgency = environment_obj.effective_urgency
        uncertainty = _clamp(
            0.62 * environment_obj.information_asymmetry
            * (1.0 - 0.5 * (environment_obj.certificate_verified + environment_obj.lock_transparency))
            + 0.18 * (1.0 - environment_obj.counterparty_reputation)
            + 0.12 * environment_obj.broken_promise_memory
            + 0.08 * environment_obj.defect_memory
        )
        scarcity_multiplier = 1.0 - 0.38 * persona_obj.scarcity_sensitivity * environment_obj.budget_scarcity
        urgency_multiplier = 1.0 + 0.24 * persona_obj.urgency_sensitivity * urgency
        information_multiplier = 1.0 - 0.28 * persona_obj.information_sensitivity * uncertainty
        reputation_multiplier = 1.0 + 0.16 * persona_obj.reputation_sensitivity * (
            environment_obj.counterparty_reputation - 0.5
        ) - 0.25 * persona_obj.reputation_sensitivity * environment_obj.broken_promise_memory \
            - 0.20 * persona_obj.reputation_sensitivity * environment_obj.defect_memory
        framing_multiplier = 1.0 + 0.16 * persona_obj.framing_sensitivity * (
            environment_obj.gain_framing - environment_obj.loss_framing
        )
        social_multiplier = 1.0 + 0.12 * persona_obj.social_proof_sensitivity * (
            environment_obj.social_proof - 0.5
        )
        willingness_to_pay = max(
            0.0,
            persona_obj.base_willingness_to_pay
            * offer_obj.value
            * scarcity_multiplier
            * urgency_multiplier
            * information_multiplier
            * reputation_multiplier
            * framing_multiplier
            * social_multiplier,
        )
        willingness_to_pay = _finite(willingness_to_pay, "willingness_to_pay")

        trust_score = _clamp(
            0.12
            + 0.28 * environment_obj.counterparty_reputation
            + 0.20 * environment_obj.certificate_verified
            + 0.16 * environment_obj.lock_transparency
            + 0.10 * environment_obj.social_proof
            + 0.06 * environment_obj.gain_framing
            - 0.22 * uncertainty
            - 0.20 * environment_obj.broken_promise_memory
            - 0.18 * environment_obj.defect_memory
            - 0.06 * environment_obj.loss_framing
        )
        trust_threshold = _clamp(
            persona_obj.base_trust_threshold
            + 0.20 * persona_obj.risk_aversion
            + 0.16 * persona_obj.information_sensitivity * environment_obj.information_asymmetry
            + 0.18 * persona_obj.reputation_sensitivity * environment_obj.broken_promise_memory
            + 0.14 * persona_obj.reputation_sensitivity * environment_obj.defect_memory
            - 0.13 * environment_obj.certificate_verified
            - 0.10 * environment_obj.lock_transparency
            - 0.08 * environment_obj.counterparty_reputation
            - 0.06 * environment_obj.social_proof
            - 0.05 * urgency,
        )
        utility_margin = _finite(
            (willingness_to_pay - offer_obj.price) / max(offer_obj.value, _EPSILON),
            "utility_margin",
        )
        price_pressure = _finite(
            (offer_obj.price - willingness_to_pay) / max(willingness_to_pay, _EPSILON),
            "price_pressure",
        )
        trust_gap = trust_score - trust_threshold
        verification_need = _clamp(
            uncertainty + 0.25 * (1.0 - trust_score) + 0.20 * offer_obj.verification_cost
        )
        memory_pressure = _clamp(
            0.55 * environment_obj.broken_promise_memory
            + 0.45 * environment_obj.defect_memory
        )

        scores = {
            "accept": (
                0.45 + 1.50 * utility_margin + 1.20 * trust_gap
                + 0.16 * urgency + 0.10 * environment_obj.social_proof
                + 0.08 * environment_obj.gain_framing
            ),
            "reject": (
                0.18 - 1.20 * utility_margin - 1.05 * trust_gap
                + 0.40 * (1.0 - trust_score) + 0.20 * (1.0 - urgency)
            ),
            "counter_offer": (
                -0.05 + 0.95 * price_pressure + 0.65 * trust_gap
                + 0.48 * persona_obj.counter_offer_propensity
                + 0.10 * urgency - 0.18 * memory_pressure
            ),
            "defer": (
                -0.02 + 1.00 * verification_need
                + 0.38 * persona_obj.defer_propensity
                - 0.38 * urgency + 0.15 * (1.0 - abs(utility_margin))
            ),
            "verify_first": (
                -0.04 + 1.20 * verification_need
                + 0.40 * persona_obj.verification_propensity
                + 0.26 * environment_obj.information_asymmetry
                - 0.25 * urgency
            ),
            "churn": (
                -0.10 + 0.80 * (1.0 - trust_score)
                + 0.72 * memory_pressure - 0.80 * max(utility_margin, 0.0)
                + 0.22 * (1.0 - urgency) + 0.20 * persona_obj.risk_aversion
            ),
        }
        if use_stochastic:
            jitter_scale = max(persona_obj.stochastic_noise, 0.001)
            scores = {key: value + rng.gauss(0.0, jitter_scale) for key, value in scores.items()}
        decision = max(DECISIONS, key=lambda key: scores[key])
        factors = self._causal_factors(
            persona_obj,
            environment_obj,
            offer_obj,
            willingness_to_pay,
            trust_score,
            trust_threshold,
            utility_margin,
            uncertainty,
        )
        explanation = "; ".join(
            factor["explanation"] for factor in sorted(
                factors, key=lambda factor: abs(float(factor["contribution"])), reverse=True
            )[:4]
        )
        return JudgmentResult(
            persona_id=persona_obj.persona_id,
            decision=decision,  # type: ignore[arg-type]
            willingness_to_pay=willingness_to_pay,
            trust_score=trust_score,
            trust_threshold=trust_threshold,
            utility_margin=utility_margin,
            uncertainty=uncertainty,
            action_scores={key: scores[key] for key in DECISIONS},
            action_probabilities=_softmax(scores),
            causal_factors=tuple(factors),
            causal_explanation=explanation,
            stochastic=use_stochastic,
            seed=selected_seed,
            round_index=round_index,
        )

    evaluate = simulate

    @staticmethod
    def _causal_factors(
        persona: JudgmentPersona,
        environment: JudgmentEnvironment,
        offer: Offer,
        willingness_to_pay: float,
        trust_score: float,
        trust_threshold: float,
        utility_margin: float,
        uncertainty: float,
    ) -> list[dict[str, Any]]:
        factors = [
            {
                "signal": "budget_scarcity",
                "dimension": "willingness_to_pay",
                "contribution": -0.38 * persona.scarcity_sensitivity * environment.budget_scarcity,
                "explanation": f"budget scarcity reduced willingness-to-pay pressure by {environment.budget_scarcity:.3f}",
            },
            {
                "signal": "time_or_expiry_urgency",
                "dimension": "willingness_to_pay",
                "contribution": 0.24 * persona.urgency_sensitivity * environment.effective_urgency,
                "explanation": f"urgency changed willingness-to-pay through a {environment.effective_urgency:.3f} time signal",
            },
            {
                "signal": "information_asymmetry",
                "dimension": "uncertainty",
                "contribution": uncertainty,
                "explanation": f"information asymmetry produced uncertainty {uncertainty:.3f}",
            },
            {
                "signal": "verified_certificate_and_transparent_lock",
                "dimension": "trust_score",
                "contribution": 0.20 * environment.certificate_verified + 0.16 * environment.lock_transparency,
                "explanation": f"certificate/lock verification moved trust score to {trust_score:.3f}",
            },
            {
                "signal": "reputation_and_broken_promise_memory",
                "dimension": "trust_threshold",
                "contribution": 0.18 * environment.broken_promise_memory + 0.14 * environment.defect_memory,
                "explanation": f"counterparty memory moved the trust threshold to {trust_threshold:.3f}",
            },
            {
                "signal": "framing_and_social_proof",
                "dimension": "willingness_to_pay",
                "contribution": 0.16 * (environment.gain_framing - environment.loss_framing)
                + 0.12 * (environment.social_proof - 0.5),
                "explanation": f"framing/social proof changed the offer margin to {utility_margin:.3f}",
            },
            {
                "signal": "offer_price",
                "dimension": "utility_margin",
                "contribution": -offer.price,
                "explanation": f"the offer price is {offer.price:.3f} against willingness-to-pay {willingness_to_pay:.3f}",
            },
        ]
        return factors


# Short names are part of the SDK surface for callers that prefer a compact API.
JudgmentEngine = ConditionDependentJudgmentEngine
ConditionState = JudgmentEnvironment
Persona = JudgmentPersona


def simulate_judgment(
    persona: JudgmentPersona | Mapping[str, Any],
    environment: JudgmentEnvironment | Mapping[str, Any],
    offer: Offer | Mapping[str, Any] | None = None,
    *,
    seed: int | None = None,
    stochastic: bool = False,
    round_index: int = 0,
) -> JudgmentResult:
    """Convenience SDK function for one judgment."""
    return ConditionDependentJudgmentEngine(stochastic=stochastic).simulate(
        persona, environment, offer, seed=seed, round_index=round_index
    )


@dataclass(frozen=True)
class SensitivityPoint:
    value: float
    decision: Decision
    willingness_to_pay: float
    trust_score: float
    trust_threshold: float
    utility_margin: float
    causal_explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "decision": self.decision,
            "willingness_to_pay": self.willingness_to_pay,
            "trust_score": self.trust_score,
            "trust_threshold": self.trust_threshold,
            "utility_margin": self.utility_margin,
            "causal_explanation": self.causal_explanation,
        }


@dataclass(frozen=True)
class TippingPoint:
    variable: str
    lower_value: float
    upper_value: float
    boundary_value: float
    discrete_value: float
    decision_before: Decision
    decision_after: Decision
    exact_on_grid: bool
    causal_explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "variable": self.variable,
            "lower_value": self.lower_value,
            "upper_value": self.upper_value,
            "boundary_value": self.boundary_value,
            "discrete_value": self.discrete_value,
            "decision_before": self.decision_before,
            "decision_after": self.decision_after,
            "exact_on_grid": self.exact_on_grid,
            "causal_explanation": self.causal_explanation,
        }


@dataclass(frozen=True)
class SensitivitySweep:
    variable: str
    points: tuple[SensitivityPoint, ...]
    tipping_points: tuple[TippingPoint, ...]
    base_environment: dict[str, Any]
    model_version: str = MODEL_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "variable": self.variable,
            "points": [point.to_dict() for point in self.points],
            "tipping_points": [point.to_dict() for point in self.tipping_points],
            "base_environment": dict(self.base_environment),
            "model_version": self.model_version,
        }


class CounterfactualSensitivityEngine:
    """Sweep one environment variable while holding every other input fixed."""

    def __init__(self, engine: ConditionDependentJudgmentEngine | None = None) -> None:
        self.engine = engine or ConditionDependentJudgmentEngine()

    def sweep(
        self,
        persona: JudgmentPersona | Mapping[str, Any],
        environment: JudgmentEnvironment | Mapping[str, Any],
        variable: str,
        values: Iterable[float],
        offer: Offer | Mapping[str, Any] | None = None,
        *,
        seed: int | None = None,
        stochastic: bool = False,
        refine: bool = True,
        tolerance: float = 1e-9,
    ) -> SensitivitySweep:
        persona_obj = JudgmentPersona.from_dict(persona)
        environment_obj = JudgmentEnvironment.from_dict(environment)
        offer_obj = Offer.from_dict(offer)
        if not isinstance(variable, str):
            raise JudgmentValidationError("sweep variable must be a string")
        if variable not in {field.name for field in fields(environment_obj)}:
            raise JudgmentValidationError(f"unknown sweep variable: {variable}")
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
            raise JudgmentValidationError("tolerance must be a finite positive number")
        tolerance = float(tolerance)
        if not math.isfinite(tolerance) or tolerance <= 0:
            raise JudgmentValidationError("tolerance must be a finite positive number")
        try:
            iterator = iter(values)
        except Exception as error:
            raise JudgmentValidationError("values must be iterable") from error
        numeric_value_set: set[float] = set()
        try:
            for index, value in enumerate(iterator):
                if index >= _MAX_SWEEP_VALUES:
                    raise JudgmentValidationError(
                        f"values must contain no more than {_MAX_SWEEP_VALUES} items"
                    )
                numeric_value_set.add(_number(value, f"values[{index}]", minimum=0.0, maximum=1.0))
        except JudgmentValidationError:
            raise
        except Exception as error:
            raise JudgmentValidationError("values iterator failed") from error
        numeric_values = sorted(numeric_value_set)
        if len(numeric_values) < 2:
            raise JudgmentValidationError("values must contain at least two unique numbers")

        def evaluate(value: float, point_index: int = 0) -> JudgmentResult:
            changed = replace(environment_obj, **{variable: value})
            return self.engine.simulate(
                persona_obj,
                changed,
                offer_obj,
                seed=seed,
                stochastic=stochastic,
                round_index=point_index,
            )

        results = [evaluate(value, index) for index, value in enumerate(numeric_values)]
        points = tuple(
            SensitivityPoint(
                value=value,
                decision=result.decision,
                willingness_to_pay=result.willingness_to_pay,
                trust_score=result.trust_score,
                trust_threshold=result.trust_threshold,
                utility_margin=result.utility_margin,
                causal_explanation=result.causal_explanation,
            )
            for value, result in zip(numeric_values, results)
        )
        tipping: list[TippingPoint] = []
        refinement_evaluations = 0

        def transition_brackets(
            left_value: float,
            left_result: JudgmentResult,
            right_value: float,
            right_result: JudgmentResult,
        ) -> list[tuple[float, JudgmentResult, float, JudgmentResult]]:
            """Find deterministic transitions visible inside one grid interval."""
            if stochastic or not refine:
                return [(left_value, left_result, right_value, right_result)]
            brackets: list[tuple[float, JudgmentResult, float, JudgmentResult]] = []
            pending = [(left_value, left_result, right_value, right_result, 0)]
            nonlocal refinement_evaluations
            while pending:
                lower_value, lower_result, upper_value, upper_result, depth = pending.pop()
                if upper_value - lower_value <= tolerance or depth >= 80:
                    if lower_result.decision != upper_result.decision:
                        brackets.append((lower_value, lower_result, upper_value, upper_result))
                    continue
                refinement_evaluations += 1
                if refinement_evaluations > _MAX_SWEEP_REFINEMENT_EVALUATIONS:
                    raise JudgmentValidationError(
                        "sweep refinement exceeded the deterministic evaluation limit"
                    )
                middle_value = (lower_value + upper_value) / 2.0
                middle_result = evaluate(middle_value)
                samples = [
                    (lower_value, lower_result),
                    (middle_value, middle_result),
                    (upper_value, upper_result),
                ]
                if (
                    middle_result.decision == lower_result.decision
                    == upper_result.decision
                ):
                    # A single midpoint can hide two transitions on one side
                    # of the interval.  Three evenly spaced probes preserve a
                    # bounded sweep while exposing those broad interior bands.
                    quarter_value = (lower_value + middle_value) / 2.0
                    three_quarter_value = (middle_value + upper_value) / 2.0
                    refinement_evaluations += 2
                    if refinement_evaluations > _MAX_SWEEP_REFINEMENT_EVALUATIONS:
                        raise JudgmentValidationError(
                            "sweep refinement exceeded the deterministic evaluation limit"
                        )
                    samples = [
                        (lower_value, lower_result),
                        (quarter_value, evaluate(quarter_value)),
                        (middle_value, middle_result),
                        (three_quarter_value, evaluate(three_quarter_value)),
                        (upper_value, upper_result),
                    ]
                    if len({result.decision for _, result in samples}) == 1:
                        continue
                for left, right in zip(samples, samples[1:]):
                    if left[1].decision != right[1].decision:
                        pending.append((*left, *right, depth + 1))
            brackets.sort(key=lambda bracket: bracket[0])
            return brackets

        for index in range(1, len(points)):
            before, after = points[index - 1], points[index]
            if before.decision == after.decision and (stochastic or not refine):
                continue
            brackets = transition_brackets(
                before.value,
                results[index - 1],
                after.value,
                results[index],
            )
            for lower, lower_result, upper, upper_result in brackets:
                boundary = upper
                explanation = (
                    f"{variable} crossed the decision boundary from {lower_result.decision} to "
                    f"{upper_result.decision}. At the observed transition, willingness-to-pay was "
                    f"{upper_result.willingness_to_pay:.6f}, trust score was "
                    f"{upper_result.trust_score:.6f}, and trust threshold was "
                    f"{upper_result.trust_threshold:.6f}. {upper_result.causal_explanation}"
                )
                tipping.append(TippingPoint(
                    variable=variable,
                    lower_value=lower,
                    upper_value=upper,
                    boundary_value=boundary,
                    discrete_value=after.value,
                    decision_before=lower_result.decision,
                    decision_after=upper_result.decision,
                    exact_on_grid=math.isclose(boundary, after.value, abs_tol=tolerance),
                    causal_explanation=explanation,
                ))
        return SensitivitySweep(
            variable=variable,
            points=points,
            tipping_points=tuple(tipping),
            base_environment=environment_obj.to_dict(),
        )

    find_tipping_points = sweep


def sweep_counterfactuals(
    persona: JudgmentPersona | Mapping[str, Any],
    environment: JudgmentEnvironment | Mapping[str, Any],
    variable: str,
    values: Iterable[float],
    offer: Offer | Mapping[str, Any] | None = None,
    *,
    seed: int | None = None,
    stochastic: bool = False,
) -> SensitivitySweep:
    """Convenience SDK function for a one-variable counterfactual sweep."""
    return CounterfactualSensitivityEngine().sweep(
        persona, environment, variable, values, offer, seed=seed, stochastic=stochastic
    )


@dataclass
class JudgmentKernel:
    """Stateful per-person kernel used by Human30 multi-round simulations."""

    persona: JudgmentPersona
    seed: int | None = None
    broken_promise_memory: float = 0.0
    defect_memory: float = 0.0

    def __post_init__(self) -> None:
        self.persona = JudgmentPersona.from_dict(self.persona)
        if self.seed is not None and (isinstance(self.seed, bool) or not isinstance(self.seed, int)):
            raise JudgmentValidationError("seed must be an integer or null")
        self.broken_promise_memory = _unit(self.broken_promise_memory, "broken_promise_memory")
        self.defect_memory = _unit(self.defect_memory, "defect_memory")

    def decide(
        self,
        environment: JudgmentEnvironment | Mapping[str, Any],
        offer: Offer | Mapping[str, Any] | None = None,
        *,
        round_index: int = 0,
        stochastic: bool = False,
    ) -> JudgmentResult:
        environment_obj = JudgmentEnvironment.from_dict(environment)
        environment_obj = replace(
            environment_obj,
            broken_promise_memory=max(environment_obj.broken_promise_memory, self.broken_promise_memory),
            defect_memory=max(environment_obj.defect_memory, self.defect_memory),
        )
        return ConditionDependentJudgmentEngine(stochastic=stochastic, seed=self.seed).simulate(
            self.persona, environment_obj, offer, round_index=round_index
        )

    def observe_counterparty(self, *, promise_broken: bool = False, defect_observed: bool = False) -> None:
        if not isinstance(promise_broken, bool) or not isinstance(defect_observed, bool):
            raise JudgmentValidationError("counterparty observations must be booleans")
        self.broken_promise_memory = _clamp(
            self.broken_promise_memory * 0.75 + (0.35 if promise_broken else 0.0)
        )
        self.defect_memory = _clamp(
            self.defect_memory * 0.75 + (0.40 if defect_observed else 0.0)
        )


# The public individual kernel is the stateful per-person implementation.
IndividualJudgmentKernel = JudgmentKernel


__all__ = [
    "DECISIONS",
    "MODEL_VERSION",
    "ConditionDependentJudgmentEngine",
    "CounterfactualSensitivityEngine",
    "ConditionState",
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
]
