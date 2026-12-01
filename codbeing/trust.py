"""Bayesian trust, prospect utility, and probability calibration primitives.

The functions in this module are small, dependency-free simulation tools.  A
trust score is a posterior mean over a counterparty's reliability.  Delivery
and warranty events can carry different betrayal weights, which lets one
broken promise move the posterior more than one routine success.  Prospect
utility uses a reference point, diminishing sensitivity, and loss aversion.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any, Iterable, Mapping


_EPSILON = 1e-12
_MAX_CALIBRATION_BINS = 10_000
_MAX_CALIBRATION_SAMPLES = 100_000
_MAX_TRUST_OBSERVATIONS = 100_000
TRUST_OUTCOMES = (
    "honest_delivery",
    "broken_good_defect",
    "warranty_honored",
    "warranty_breached",
)
PROSPECT_ACTIONS = ("accept", "counter_offer", "reject", "churn")


class TrustValidationError(ValueError):
    """Raised when a trust or utility input is outside its declared bounds."""


def _bounded_collect(
    values: Iterable[Any],
    *,
    name: str,
    limit: int,
    iterator_error: str,
) -> tuple[Any, ...]:
    """Materialize an iterable without allowing an unbounded caller to hang us."""
    try:
        iterator = iter(values)
    except Exception as error:
        raise TrustValidationError(iterator_error) from error
    collected: list[Any] = []
    while True:
        if len(collected) >= limit:
            try:
                next(iterator)
            except StopIteration:
                return tuple(collected)
            except Exception as error:
                raise TrustValidationError(iterator_error) from error
            raise TrustValidationError(f"{name} must contain no more than {limit} items")
        try:
            collected.append(next(iterator))
        except StopIteration:
            return tuple(collected)
        except Exception as error:
            raise TrustValidationError(iterator_error) from error


def _finite(value: Any, name: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TrustValidationError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError) as error:
        raise TrustValidationError(f"{name} must be a finite number") from error
    if not math.isfinite(number):
        raise TrustValidationError(f"{name} must be a finite number")
    if minimum is not None and number < minimum:
        raise TrustValidationError(f"{name} must be >= {minimum}")
    return number


def _unit(value: Any, name: str) -> float:
    number = _finite(value, name, minimum=0.0)
    if number > 1.0:
        raise TrustValidationError(f"{name} must be <= 1.0")
    return number


def _probability(value: Any, name: str) -> float:
    if isinstance(value, BayesianTrustPosterior):
        return value.mean
    return _unit(value, name)


def _trust_probability(
    trust_score: float | BayesianTrustPosterior,
    trust_posterior: BayesianTrustPosterior | None,
) -> float:
    if trust_posterior is not None:
        if not isinstance(trust_posterior, BayesianTrustPosterior):
            raise TrustValidationError("trust_posterior must be a BayesianTrustPosterior")
        trust_score = trust_posterior
    return _probability(trust_score, "trust_score")


def _curvature(value: Any, name: str) -> float:
    number = _finite(value, name, minimum=_EPSILON)
    if number > 1.0:
        raise TrustValidationError(f"{name} must be <= 1.0")
    return number


def _binary_label(value: Any, name: str) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (OverflowError, ValueError) as error:
            raise TrustValidationError(f"{name} must be binary") from error
        if math.isfinite(number) and number in (0.0, 1.0):
            return number
    raise TrustValidationError(f"{name} must be binary")


def _normalise_outcome(outcome: Any) -> str:
    if not isinstance(outcome, str) or not outcome.strip():
        raise TrustValidationError("outcome must be a non-empty string")
    key = outcome.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "honest": "honest_delivery",
        "delivery_honest": "honest_delivery",
        "delivered": "honest_delivery",
        "good_delivery": "honest_delivery",
        "broken_good": "broken_good_defect",
        "defect": "broken_good_defect",
        "good_defect": "broken_good_defect",
        "broken_delivery": "broken_good_defect",
        "warranty_honour": "warranty_honored",
        "warranty_success": "warranty_honored",
        "warranty_breach": "warranty_breached",
        "betrayal": "warranty_breached",
        "betrayed": "warranty_breached",
        "failure": "warranty_breached",
    }
    key = aliases.get(key, key)
    if key not in TRUST_OUTCOMES:
        accepted = ", ".join(TRUST_OUTCOMES)
        raise TrustValidationError(f"outcome must be one of {accepted}")
    return key


def _is_success(outcome: str) -> bool:
    return outcome in {"honest_delivery", "warranty_honored"}


def _observation_evidence(
    observations: tuple["TrustObservation", ...], betrayal_weight: float
) -> tuple[float, float]:
    try:
        success_evidence = math.fsum(
            observation.weight
            for observation in observations
            if _is_success(observation.outcome)
        )
        failure_evidence = math.fsum(
            observation.weight
            for observation in observations
            if not _is_success(observation.outcome)
        ) * betrayal_weight
    except OverflowError as error:
        raise TrustValidationError("serialized observations exceed finite evidence") from error
    if not math.isfinite(success_evidence) or not math.isfinite(failure_evidence):
        raise TrustValidationError("serialized observations exceed finite evidence")
    return success_evidence, failure_evidence


def _validate_observation_evidence(
    alpha: float,
    beta: float,
    betrayal_weight: float,
    observations: tuple["TrustObservation", ...],
) -> None:
    success_evidence, failure_evidence = _observation_evidence(observations, betrayal_weight)
    if alpha < success_evidence + _EPSILON or beta < failure_evidence + _EPSILON:
        raise TrustValidationError("alpha and beta are inconsistent with observations")


@dataclass(frozen=True)
class TrustObservation:
    """One observed reliability event."""

    outcome: str
    weight: float = 1.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "outcome", _normalise_outcome(self.outcome))
        object.__setattr__(self, "weight", _finite(self.weight, "weight", minimum=0.0))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "TrustObservation":
        if not isinstance(value, Mapping):
            raise TrustValidationError("observation must be an object")
        try:
            unknown = [key for key in value if key not in {"outcome", "weight"}]
        except Exception as error:
            raise TrustValidationError("observation could not be decoded") from error
        if unknown:
            raise TrustValidationError(f"observation contains unknown field(s): {unknown!r}")
        if "outcome" not in value:
            raise TrustValidationError("observation.outcome is required")
        try:
            return cls(value["outcome"], value.get("weight", 1.0))
        except TrustValidationError:
            raise
        except Exception as error:
            raise TrustValidationError("observation could not be decoded") from error

    def to_dict(self) -> dict[str, Any]:
        return {"outcome": self.outcome, "weight": self.weight}


@dataclass(frozen=True)
class BayesianTrustPosterior:
    """Beta posterior for counterparty reliability.

    ``betrayal_weight`` multiplies failure evidence.  A value of two means a
    betrayal contributes twice as much to the Beta failure parameter as an
    equally weighted success contributes to the success parameter.
    """

    alpha: float = 1.0
    beta: float = 1.0
    betrayal_weight: float = 2.0
    observations: tuple[TrustObservation, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "alpha", _finite(self.alpha, "alpha", minimum=_EPSILON))
        object.__setattr__(self, "beta", _finite(self.beta, "beta", minimum=_EPSILON))
        object.__setattr__(
            self,
            "betrayal_weight",
            _finite(self.betrayal_weight, "betrayal_weight", minimum=_EPSILON),
        )
        if not math.isfinite(self.alpha + self.beta):
            raise TrustValidationError("alpha and beta total must be finite")
        if self.observations is None or isinstance(self.observations, (str, bytes, bytearray)):
            raise TrustValidationError(
                "observations must be an iterable of TrustObservation values"
            )
        if not isinstance(self.observations, tuple):
            observations = _bounded_collect(
                self.observations,
                name="observations",
                limit=_MAX_TRUST_OBSERVATIONS,
                iterator_error="observations iterator failed",
            )
            object.__setattr__(self, "observations", observations)
        elif len(self.observations) > _MAX_TRUST_OBSERVATIONS:
            raise TrustValidationError(
                f"observations must contain no more than {_MAX_TRUST_OBSERVATIONS} items"
            )
        if any(not isinstance(item, TrustObservation) for item in self.observations):
            raise TrustValidationError("observations must contain TrustObservation values")
        _validate_observation_evidence(
            self.alpha,
            self.beta,
            self.betrayal_weight,
            self.observations,
        )

    @property
    def total_evidence(self) -> float:
        return self.alpha + self.beta

    @property
    def mean(self) -> float:
        return self.alpha / self.total_evidence

    @property
    def trust_score(self) -> float:
        return self.mean

    @property
    def variance(self) -> float:
        total = self.total_evidence
        # Scale before multiplying so large, finite evidence does not turn the
        # numerator and denominator into ``inf / inf``.
        return (self.alpha / total) * (self.beta / total) / (total + 1.0)

    @property
    def betrayal_shock(self) -> float:
        return self.beta / self.total_evidence

    @property
    def repeat_rate(self) -> float:
        """Return the posterior mean used as the baseline repeat rate."""
        return self.mean

    def predictive_probability(self, outcome: str = "honest_delivery") -> float:
        """Return the next-event probability under the posterior predictive."""
        return self.mean if _is_success(_normalise_outcome(outcome)) else 1.0 - self.mean

    def update(self, outcome: str, *, weight: float = 1.0) -> "BayesianTrustPosterior":
        if len(self.observations) >= _MAX_TRUST_OBSERVATIONS:
            raise TrustValidationError(
                f"observations must contain no more than {_MAX_TRUST_OBSERVATIONS} items"
            )
        if isinstance(outcome, TrustObservation):
            if weight != 1.0:
                raise TrustValidationError("weight cannot be supplied with a TrustObservation")
            observation = outcome
        else:
            observation = TrustObservation(outcome, weight)
        if _is_success(observation.outcome):
            alpha = self.alpha + observation.weight
            beta = self.beta
        else:
            alpha = self.alpha
            try:
                beta = self.beta + observation.weight * self.betrayal_weight
            except OverflowError as error:
                raise TrustValidationError("trust update produced non-finite evidence") from error
        if not math.isfinite(alpha + beta):
            raise TrustValidationError("trust update produced non-finite evidence")
        return replace(self, alpha=alpha, beta=beta, observations=self.observations + (observation,))

    observe = update

    def update_many(self, observations: Iterable[TrustObservation | str]) -> "BayesianTrustPosterior":
        try:
            iterator = iter(observations)
        except Exception as error:
            raise TrustValidationError("observations must be iterable") from error
        if len(self.observations) >= _MAX_TRUST_OBSERVATIONS:
            try:
                next(iterator)
            except StopIteration:
                return self
            except Exception as error:
                raise TrustValidationError("observations iterator failed") from error
            raise TrustValidationError(
                f"observations must contain no more than {_MAX_TRUST_OBSERVATIONS} items"
            )
        parsed: list[TrustObservation] = []
        alpha = self.alpha
        beta = self.beta
        count = 0
        while True:
            if len(self.observations) + count >= _MAX_TRUST_OBSERVATIONS:
                try:
                    next(iterator)
                except StopIteration:
                    break
                except Exception as error:
                    raise TrustValidationError("observations iterator failed") from error
                raise TrustValidationError(
                    f"observations must contain no more than {_MAX_TRUST_OBSERVATIONS} items"
                )
            try:
                observation = next(iterator)
            except StopIteration:
                break
            except Exception as error:
                raise TrustValidationError("observations iterator failed") from error
            if isinstance(observation, TrustObservation):
                parsed_observation = TrustObservation(observation.outcome, observation.weight)
            elif isinstance(observation, Mapping):
                parsed_observation = TrustObservation.from_dict(observation)
            else:
                parsed_observation = TrustObservation(observation)
            if _is_success(parsed_observation.outcome):
                alpha += parsed_observation.weight
            else:
                try:
                    beta += parsed_observation.weight * self.betrayal_weight
                except OverflowError as error:
                    raise TrustValidationError("trust update produced non-finite evidence") from error
            if not math.isfinite(alpha + beta):
                raise TrustValidationError("trust update produced non-finite evidence")
            parsed.append(parsed_observation)
            count += 1
        if not parsed:
            return self
        return replace(self, alpha=alpha, beta=beta, observations=self.observations + tuple(parsed))

    def updated(self, outcome: str, *, weight: float = 1.0) -> "BayesianTrustPosterior":
        return self.update(outcome, weight=weight)

    def repeat_probability(self, *, betrayal_penalty: float = 1.0) -> float:
        """Estimate repeat willingness, applying an explicit betrayal penalty."""
        penalty = _finite(betrayal_penalty, "betrayal_penalty", minimum=0.0)
        return max(0.0, min(1.0, self.mean * math.exp(-penalty * self.betrayal_shock)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "alpha": self.alpha,
            "beta": self.beta,
            "betrayal_weight": self.betrayal_weight,
            "mean": self.mean,
            "variance": self.variance,
            "betrayal_shock": self.betrayal_shock,
            "observations": [observation.to_dict() for observation in self.observations],
        }

    as_dict = to_dict

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "BayesianTrustPosterior":
        if not isinstance(value, Mapping):
            raise TrustValidationError("posterior must be an object")
        try:
            unknown = [
                key
                for key in value
                if key not in {
                    "alpha",
                    "beta",
                    "betrayal_weight",
                    "observations",
                    "mean",
                    "variance",
                    "betrayal_shock",
                }
            ]
        except Exception as error:
            raise TrustValidationError("posterior could not be decoded") from error
        if unknown:
            raise TrustValidationError(f"posterior contains unknown field(s): {unknown!r}")
        raw_observations = value.get("observations", ())
        if not isinstance(raw_observations, Iterable) or isinstance(
            raw_observations, (str, bytes, bytearray)
        ):
            raise TrustValidationError("observations must be an array")
        raw_observations = _bounded_collect(
            raw_observations,
            name="observations",
            limit=_MAX_TRUST_OBSERVATIONS,
            iterator_error="observations could not be decoded",
        )
        try:
            observations = tuple(TrustObservation.from_dict(item) for item in raw_observations)
        except TrustValidationError:
            raise
        except Exception as error:
            raise TrustValidationError("observations could not be decoded") from error
        alpha = _finite(value.get("alpha", 1.0), "alpha", minimum=_EPSILON)
        beta = _finite(value.get("beta", 1.0), "beta", minimum=_EPSILON)
        betrayal_weight = _finite(
            value.get("betrayal_weight", 2.0), "betrayal_weight", minimum=_EPSILON
        )
        _validate_observation_evidence(alpha, beta, betrayal_weight, observations)
        posterior = cls(
            alpha=alpha,
            beta=beta,
            betrayal_weight=betrayal_weight,
            observations=observations,
        )
        for field_name in ("mean", "variance", "betrayal_shock"):
            if field_name in value:
                supplied = _finite(value[field_name], field_name)
                if not math.isclose(
                    supplied,
                    getattr(posterior, field_name),
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                ):
                    raise TrustValidationError(
                        f"serialized {field_name} does not match alpha and beta"
                    )
        return posterior


TrustPosterior = BayesianTrustPosterior


def update_trust(
    posterior: BayesianTrustPosterior,
    outcome: str,
    *,
    weight: float = 1.0,
) -> BayesianTrustPosterior:
    """Functional convenience wrapper for one Bayesian trust update."""
    if not isinstance(posterior, BayesianTrustPosterior):
        raise TrustValidationError("posterior must be a BayesianTrustPosterior")
    return posterior.update(outcome, weight=weight)


@dataclass(frozen=True)
class ProspectParameters:
    """Parameters for reference-dependent prospect utility."""

    loss_aversion: float = 2.25
    gain_curvature: float = 0.88
    loss_curvature: float = 0.88

    def __post_init__(self) -> None:
        object.__setattr__(self, "loss_aversion", _finite(self.loss_aversion, "loss_aversion", minimum=_EPSILON))
        object.__setattr__(self, "gain_curvature", _curvature(self.gain_curvature, "gain_curvature"))
        object.__setattr__(self, "loss_curvature", _curvature(self.loss_curvature, "loss_curvature"))


ProspectTheoryParameters = ProspectParameters


def prospect_value(
    change: float,
    *,
    loss_aversion: float = 2.25,
    diminishing_sensitivity: float = 0.88,
    gain_curvature: float | None = None,
    loss_curvature: float | None = None,
    lambda_: float | None = None,
) -> float:
    """Evaluate a gain or loss relative to a reference point."""
    change = _finite(change, "change")
    if lambda_ is not None:
        loss_aversion = lambda_
    loss_aversion = _finite(loss_aversion, "loss_aversion", minimum=_EPSILON)
    curvature = gain_curvature if change >= 0.0 else loss_curvature
    if curvature is None:
        curvature = diminishing_sensitivity
    curvature = _curvature(curvature, "curvature")
    if change >= 0.0:
        try:
            result = change ** curvature
        except OverflowError as error:
            raise TrustValidationError("change is too large for prospect utility") from error
        if not math.isfinite(result):
            raise TrustValidationError("change is too large for prospect utility")
        return result
    try:
        result = -loss_aversion * ((-change) ** curvature)
    except OverflowError as error:
        raise TrustValidationError("change is too large for prospect utility") from error
    if not math.isfinite(result):
        raise TrustValidationError("change is too large for prospect utility")
    return result


def reference_dependent_utility(
    outcome: float,
    reference: float,
    *,
    parameters: ProspectParameters | None = None,
    loss_aversion: float = 2.25,
    diminishing_sensitivity: float = 0.88,
    lambda_: float | None = None,
) -> float:
    """Return prospect value for ``outcome - reference``."""
    outcome = _finite(outcome, "outcome")
    reference = _finite(reference, "reference")
    if parameters is None:
        parameters = ProspectParameters(
            loss_aversion=loss_aversion if lambda_ is None else lambda_,
            gain_curvature=diminishing_sensitivity,
            loss_curvature=diminishing_sensitivity,
        )
    return prospect_value(
        outcome - reference,
        loss_aversion=parameters.loss_aversion,
        gain_curvature=parameters.gain_curvature,
        loss_curvature=parameters.loss_curvature,
    )


prospect_utility = reference_dependent_utility


def _softmax(logits: Mapping[str, float]) -> dict[str, float]:
    try:
        numeric_logits = {
            key: _finite(value, f"action logit {key}") for key, value in logits.items()
        }
    except Exception as error:
        raise TrustValidationError("action logits must be finite") from error
    if not numeric_logits:
        raise TrustValidationError("action logits must be finite")
    if set(numeric_logits) != set(PROSPECT_ACTIONS):
        raise TrustValidationError("action logits must contain every prospect action")
    maximum = max(numeric_logits.values())
    try:
        exponentials = {key: math.exp(value - maximum) for key, value in numeric_logits.items()}
    except (OverflowError, ValueError) as error:
        raise TrustValidationError("action logits are outside the softmax domain") from error
    total = sum(exponentials.values())
    if not math.isfinite(total) or total <= 0.0:
        raise TrustValidationError("action probabilities could not be normalized")
    probabilities = {key: exponentials[key] / total for key in PROSPECT_ACTIONS}
    if any(not math.isfinite(value) for value in probabilities.values()):
        raise TrustValidationError("action probabilities must be finite")
    return probabilities


def prospect_action_probabilities(
    *,
    value: float,
    price: float,
    reference_price: float | None = None,
    trust_score: float | BayesianTrustPosterior = 0.5,
    urgency: float = 0.0,
    scarcity: float = 0.0,
    loss_aversion: float = 2.25,
    diminishing_sensitivity: float = 0.88,
    frame: str = "gain",
    grade: str | None = None,
    quality_grade: str | None = None,
    lambda_: float | None = None,
    trust_posterior: BayesianTrustPosterior | None = None,
) -> dict[str, float]:
    """Return accept, counter, reject, and churn probabilities.

    Trust and urgency have positive monotonic effects on acceptance in the
    logits.  Scarcity strengthens urgency while the loss frame increases the
    cost of an unattractive offer.
    """
    value = _finite(value, "value", minimum=_EPSILON)
    price = _finite(price, "price", minimum=0.0)
    reference = price if reference_price is None else _finite(reference_price, "reference_price", minimum=0.0)
    trust = _trust_probability(trust_score, trust_posterior)
    urgency = _probability(urgency, "urgency")
    scarcity = _probability(scarcity, "scarcity")
    if not isinstance(frame, str) or frame.strip().lower() not in {"gain", "loss"}:
        raise TrustValidationError("frame must be 'gain' or 'loss'")
    frame = frame.strip().lower()
    def normalise_grade(value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or value.strip().upper() not in {"A", "B", "C", "D"}:
            raise TrustValidationError("grade must be A, B, C, or D")
        return value.strip().upper()

    normalised_grade = normalise_grade(grade)
    normalised_quality_grade = normalise_grade(quality_grade)
    if (normalised_grade is not None and normalised_quality_grade is not None
            and normalised_grade != normalised_quality_grade):
        raise TrustValidationError("grade and quality_grade must match")
    selected_grade = normalised_quality_grade or normalised_grade
    grade_adjustment = 0.0 if selected_grade is None else {
        "A": 0.18,
        "B": 0.0,
        "C": -0.24,
        "D": -0.48,
    }[selected_grade]
    utility = reference_dependent_utility(
        value - price,
        0.0,
        loss_aversion=loss_aversion,
        diminishing_sensitivity=diminishing_sensitivity,
        lambda_=lambda_,
    )
    reference_change = value - reference
    if frame == "loss":
        reference_change = -abs(reference_change)
    reference_gain = prospect_value(
        reference_change,
        loss_aversion=loss_aversion,
        diminishing_sensitivity=diminishing_sensitivity,
        lambda_=lambda_,
    )
    urgency_pressure = urgency * (0.7 + 0.8 * scarcity)
    logits = {
        "accept": 0.90 * utility + 1.55 * trust + 1.10 * urgency_pressure + 0.35 * reference_gain + grade_adjustment,
        "counter_offer": 0.30 * utility + 0.25 * trust + 0.30 * urgency_pressure - 0.25 * price,
        "reject": -0.65 * utility + 0.75 * (1.0 - trust) - 0.25 * urgency_pressure,
        "churn": -0.35 * utility + 1.35 * (1.0 - trust) + 0.15 * (1.0 - urgency),
    }
    return _softmax(logits)


def prospect_willingness_to_pay(
    value: float,
    *,
    reference_price: float = 0.0,
    trust_score: float | BayesianTrustPosterior = 0.5,
    urgency: float = 0.0,
    scarcity: float = 0.0,
    loss_aversion: float = 2.25,
    diminishing_sensitivity: float = 0.88,
    lambda_: float | None = None,
    trust_posterior: BayesianTrustPosterior | None = None,
) -> float:
    """Convert prospect utility into a positive willingness-to-pay estimate."""
    value = _finite(value, "value", minimum=_EPSILON)
    reference = _finite(reference_price, "reference_price", minimum=0.0)
    trust = _trust_probability(trust_score, trust_posterior)
    urgency = _probability(urgency, "urgency")
    scarcity = _probability(scarcity, "scarcity")
    gain = max(
        0.0,
        prospect_value(
            value - reference,
            loss_aversion=loss_aversion,
            diminishing_sensitivity=diminishing_sensitivity,
            lambda_=lambda_,
        ),
    )
    result = value * (0.55 + 0.35 * trust + 0.10 * urgency + 0.05 * scarcity) + 0.08 * gain
    if not math.isfinite(result):
        raise TrustValidationError("willingness_to_pay must be finite")
    return max(0.0, result)


def _validated_forecasts(
    probabilities: Iterable[float], outcomes: Iterable[bool | int | float]
) -> tuple[tuple[float, float], ...]:
    probability_values = _bounded_collect(
        probabilities,
        name="probabilities",
        limit=_MAX_CALIBRATION_SAMPLES,
        iterator_error="probabilities and outcomes must be iterable",
    )
    outcome_values = _bounded_collect(
        outcomes,
        name="outcomes",
        limit=_MAX_CALIBRATION_SAMPLES,
        iterator_error="probabilities and outcomes must be iterable",
    )
    if len(probability_values) != len(outcome_values) or not probability_values:
        raise TrustValidationError("probabilities and outcomes must have the same non-zero length")
    validated = []
    for index, (probability, outcome) in enumerate(zip(probability_values, outcome_values)):
        prediction = _probability(probability, f"probabilities[{index}]")
        label = _binary_label(outcome, f"outcomes[{index}]")
        validated.append((prediction, label))
    return tuple(validated)


def brier_score(probabilities: Iterable[float], outcomes: Iterable[bool | int | float]) -> float:
    """Compute mean squared error for binary probability forecasts."""
    validated = _validated_forecasts(probabilities, outcomes)
    return sum((prediction - label) ** 2 for prediction, label in validated) / len(validated)


def expected_calibration_error(
    probabilities: Iterable[float],
    outcomes: Iterable[bool | int | float],
    *,
    bins: int = 10,
) -> float:
    """Compute equal-width expected calibration error for binary forecasts."""
    if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
        raise TrustValidationError("bins must be a positive integer")
    if bins > _MAX_CALIBRATION_BINS:
        raise TrustValidationError(f"bins must be <= {_MAX_CALIBRATION_BINS}")
    validated = _validated_forecasts(probabilities, outcomes)
    total = len(validated)
    counts = [0] * bins
    probability_totals = [0.0] * bins
    outcome_totals = [0.0] * bins
    for prediction, label in validated:
        bin_index = min(int(prediction * bins), bins - 1)
        counts[bin_index] += 1
        probability_totals[bin_index] += prediction
        outcome_totals[bin_index] += label
    error = 0.0
    for count, probability_sum, outcome_sum in zip(counts, probability_totals, outcome_totals):
        if count:
            confidence = probability_sum / count
            accuracy = outcome_sum / count
            error += count / total * abs(confidence - accuracy)
    return error


@dataclass(frozen=True)
class CalibrationMetrics:
    brier: float
    ece: float
    sample_size: int
    bins: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "brier", _finite(self.brier, "brier", minimum=0.0))
        object.__setattr__(self, "ece", _finite(self.ece, "ece", minimum=0.0))
        if self.brier > 1.0:
            raise TrustValidationError("brier must be <= 1.0")
        if self.ece > 1.0:
            raise TrustValidationError("ece must be <= 1.0")
        if isinstance(self.sample_size, bool) or not isinstance(self.sample_size, int) or self.sample_size < 1:
            raise TrustValidationError("sample_size must be a positive integer")
        if self.sample_size > _MAX_CALIBRATION_SAMPLES:
            raise TrustValidationError(
                f"sample_size must be <= {_MAX_CALIBRATION_SAMPLES}"
            )
        if isinstance(self.bins, bool) or not isinstance(self.bins, int) or not 1 <= self.bins <= _MAX_CALIBRATION_BINS:
            raise TrustValidationError(f"bins must be an integer from 1 to {_MAX_CALIBRATION_BINS}")

    @property
    def brier_score(self) -> float:
        return self.brier

    @property
    def expected_calibration_error(self) -> float:
        return self.ece

    def to_dict(self) -> dict[str, Any]:
        return {"brier_score": self.brier, "ece": self.ece, "sample_size": self.sample_size, "bins": self.bins}

    as_dict = to_dict


def calibration_metrics(
    probabilities: Iterable[float], outcomes: Iterable[bool | int | float], *, bins: int = 10
) -> CalibrationMetrics:
    validated = _validated_forecasts(probabilities, outcomes)
    return CalibrationMetrics(
        brier=sum((prediction - label) ** 2 for prediction, label in validated) / len(validated),
        ece=expected_calibration_error(
            (prediction for prediction, _ in validated),
            (label for _, label in validated),
            bins=bins,
        ),
        sample_size=len(validated),
        bins=bins,
    )


calibration_report = calibration_metrics

# Short functional names keep the primitives convenient at a REPL while the
# descriptive names remain the canonical documentation surface.
action_probabilities = prospect_action_probabilities
bayesian_trust_update = update_trust
update_trust_posterior = update_trust
willingness_to_pay = prospect_willingness_to_pay


__all__ = [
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
]
