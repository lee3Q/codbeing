"""Reproducible empirical scenario runs for the Human30 bridge.

The scenarios exercise the bridge protocol with fictional Agent Market and
SaaS proposal conditions.  They measure the model's structured outputs for a
fixed cohort and seed.  The measurements are simulation observations, not
claims about real people or markets.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .bridge import BRIDGE_PROTOCOL, BRIDGE_VERSION, HUMAN30_SIZE, run_bridge_request
from .judgment import DECISIONS


DEFAULT_BENCHMARK_SEED = 20261130
BENCHMARK_VERSION = "codbeing-empirical-scenarios-v1"


def _case(
    name: str,
    environment: Mapping[str, Any],
    offer: Mapping[str, Any],
    *,
    observations: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return {
        "name": name,
        "environment": dict(environment),
        "offer": dict(offer),
        "observations": [dict(observation) for observation in observations],
    }


def _scenario_cases() -> tuple[dict[str, Any], ...]:
    return (
        {
            "scenario_id": "agent-market-perishable-food",
            "domain": "Agent Market",
            "hypothesis": "가격·등급·신뢰·유통기한 조건이 식품 거래의 수락, 검증, 흥정 분포를 바꾼다.",
            "rounds": (
                _case(
                    "grade-b-trust-haggle",
                    {
                        "budget_scarcity": 0.30,
                        "time_urgency": 0.20,
                        "expiry_urgency": 0.60,
                        "information_asymmetry": 0.25,
                        "certificate_verified": 0.60,
                        "lock_transparency": 0.50,
                        "counterparty_reputation": 0.60,
                        "gain_framing": 0.50,
                        "loss_framing": 0.40,
                        "social_proof": 0.50,
                    },
                    {
                        "price": 1.20,
                        "value": 1.00,
                        "reference_price": 0.90,
                        "verification_cost": 0.10,
                        "reversibility": 0.30,
                        "label": "grade-B-near-expiry-haggle",
                    },
                ),
                _case(
                    "promise-broken-after-haggle",
                    {
                        "budget_scarcity": 0.30,
                        "time_urgency": 0.20,
                        "expiry_urgency": 0.85,
                        "information_asymmetry": 0.55,
                        "certificate_verified": 0.20,
                        "lock_transparency": 0.20,
                        "counterparty_reputation": 0.45,
                        "gain_framing": 0.30,
                        "loss_framing": 0.75,
                        "social_proof": 0.25,
                    },
                    {
                        "price": 0.95,
                        "value": 0.90,
                        "reference_price": 0.70,
                        "verification_cost": 0.25,
                        "reversibility": 0.20,
                        "label": "grade-C-dented-and-expiring",
                    },
                    observations=(
                        {"persona_id": "human30-01", "promise_broken": True},
                        {"persona_id": "human30-02", "defect_observed": True},
                    ),
                ),
            ),
        },
        {
            "scenario_id": "saas-product-proposal-adoption",
            "domain": "SaaS/product proposal",
            "hypothesis": "제품 제안의 검증 가능성, 투명성, 평판, 사회적 증거가 도입 의향 분포를 바꾼다.",
            "rounds": (
                _case(
                    "opaque-first-proposal",
                    {
                        "budget_scarcity": 0.60,
                        "time_urgency": 0.10,
                        "information_asymmetry": 0.65,
                        "certificate_verified": 0.10,
                        "lock_transparency": 0.10,
                        "counterparty_reputation": 0.35,
                        "gain_framing": 0.30,
                        "loss_framing": 0.80,
                        "social_proof": 0.15,
                    },
                    {
                        "price": 1.10,
                        "value": 1.00,
                        "reference_price": 0.80,
                        "verification_cost": 0.50,
                        "reversibility": 0.10,
                        "label": "saas-proposal-opaque",
                    },
                ),
                _case(
                    "transparent-proof-backed-proposal",
                    {
                        "budget_scarcity": 0.25,
                        "time_urgency": 0.20,
                        "information_asymmetry": 0.15,
                        "certificate_verified": 0.90,
                        "lock_transparency": 0.85,
                        "counterparty_reputation": 0.90,
                        "gain_framing": 0.80,
                        "loss_framing": 0.20,
                        "social_proof": 0.90,
                    },
                    {
                        "price": 0.95,
                        "value": 1.35,
                        "reference_price": 1.10,
                        "verification_cost": 0.10,
                        "reversibility": 0.75,
                        "label": "saas-proposal-proof-backed",
                    },
                ),
            ),
        },
    )


def _summary(response: Mapping[str, Any]) -> dict[str, Any]:
    _assert_finite_values(response, "bridge response")
    summary = response["summary"]
    counts = dict(summary["decision_counts"])
    cohort_size = int(summary["cohort_size"])
    return {
        "cohort_size": cohort_size,
        "decision_counts": counts,
        "acceptance_rate": round(counts["accept"] / cohort_size, 6),
        "counter_offer_rate": round(counts["counter_offer"] / cohort_size, 6),
        "verification_rate": round(counts["verify_first"] / cohort_size, 6),
        "mean_willingness_to_pay": round(float(summary["mean_willingness_to_pay"]), 6),
        "mean_trust_score": round(float(summary["mean_trust_score"]), 6),
        "mean_trust_threshold": round(float(summary["mean_trust_threshold"]), 6),
    }


def _assert_finite_values(value: Any, path: str) -> None:
    """Reject non-finite numeric values anywhere in a benchmark response."""
    if isinstance(value, bool):
        return
    if isinstance(value, float) and not math.isfinite(value):
        raise AssertionError(f"{path} contains a non-finite number")
    if isinstance(value, Mapping):
        for key, child in value.items():
            _assert_finite_values(child, f"{path}.{key}")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, child in enumerate(value):
            _assert_finite_values(child, f"{path}[{index}]")


def _is_finite_metric(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _validate_round_summary(summary: Mapping[str, Any], label: str) -> None:
    if not isinstance(summary, Mapping):
        raise AssertionError(f"{label} summary must be an object")
    if summary.get("cohort_size") != HUMAN30_SIZE:
        raise AssertionError(f"{label} must simulate a Human30 cohort")
    counts = summary.get("decision_counts")
    if not isinstance(counts, Mapping) or set(counts) != set(DECISIONS):
        raise AssertionError(f"{label} has an invalid decision count set")
    if any(isinstance(count, bool) or not isinstance(count, int) or count < 0 for count in counts.values()):
        raise AssertionError(f"{label} has invalid decision counts")
    if sum(counts.values()) != HUMAN30_SIZE:
        raise AssertionError(f"{label} decision counts do not sum to Human30")
    for field in (
        "acceptance_rate",
        "counter_offer_rate",
        "verification_rate",
        "mean_willingness_to_pay",
        "mean_trust_score",
        "mean_trust_threshold",
    ):
        value = summary.get(field)
        if not _is_finite_metric(value):
            raise AssertionError(f"{label}.{field} must be finite")
    for field in ("acceptance_rate", "counter_offer_rate", "verification_rate"):
        if not 0.0 <= float(summary[field]) <= 1.0:
            raise AssertionError(f"{label}.{field} must be between 0 and 1")


def _run_scenario(scenario: Mapping[str, Any], seed: int) -> dict[str, Any]:
    cohort: Mapping[str, Any] | None = None
    rounds: list[dict[str, Any]] = []
    for round_index, case in enumerate(scenario["rounds"]):
        payload: dict[str, Any] = {
            "protocol": BRIDGE_PROTOCOL,
            "version": BRIDGE_VERSION,
            "operation": "cohort_round",
            "cohort_id": str(scenario["scenario_id"]),
            "seed": seed,
            "round_index": round_index,
            "stochastic": False,
            "environment": case["environment"],
            "offer": case["offer"],
            "observations": case["observations"],
        }
        if cohort is not None:
            payload["cohort"] = cohort
        response = run_bridge_request(payload)
        cohort = response["cohort"]
        rounds.append(
            {
                "round_index": round_index,
                "case": case["name"],
                "offer_label": case["offer"]["label"],
                "summary": _summary(response),
                "memory_updates": case["observations"],
            }
        )
    return {
        "scenario_id": scenario["scenario_id"],
        "domain": scenario["domain"],
        "hypothesis": scenario["hypothesis"],
        "rounds": rounds,
    }


def run_empirical_benchmarks(seed: int = DEFAULT_BENCHMARK_SEED) -> dict[str, Any]:
    """Run all fixed scenarios and return a JSON-compatible report."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError("seed must be an integer")
    return {
        "benchmark_version": BENCHMARK_VERSION,
        "seed": seed,
        "cohort_size": HUMAN30_SIZE,
        "scenarios": [_run_scenario(scenario, seed) for scenario in _scenario_cases()],
    }


def validate_empirical_benchmarks(report: Mapping[str, Any]) -> None:
    """Validate scenario coverage and directional benchmark expectations."""
    if not isinstance(report, Mapping):
        raise AssertionError("benchmark report must be an object")
    _assert_finite_values(report, "benchmark report")
    if report.get("benchmark_version") != BENCHMARK_VERSION:
        raise AssertionError("unexpected benchmark version")
    if report.get("cohort_size") != HUMAN30_SIZE:
        raise AssertionError("benchmark report must use a Human30 cohort")
    raw_scenarios = report.get("scenarios")
    if not isinstance(raw_scenarios, Sequence) or isinstance(raw_scenarios, (str, bytes, bytearray)):
        raise AssertionError("benchmark scenarios must be an array")
    scenarios: dict[str, Mapping[str, Any]] = {}
    for index, scenario in enumerate(raw_scenarios):
        if not isinstance(scenario, Mapping):
            raise AssertionError(f"benchmark scenario {index} must be an object")
        scenario_id = scenario.get("scenario_id")
        if not isinstance(scenario_id, str) or not scenario_id:
            raise AssertionError(f"benchmark scenario {index} must have a non-empty scenario_id")
        if scenario_id in scenarios:
            raise AssertionError(f"duplicate benchmark scenario: {scenario_id}")
        scenarios[scenario_id] = scenario
    expected_ids = {"agent-market-perishable-food", "saas-product-proposal-adoption"}
    if set(scenarios) != expected_ids:
        raise AssertionError(f"unexpected benchmark scenarios: {sorted(scenarios)}")
    for scenario in scenarios.values():
        rounds = scenario.get("rounds")
        if not isinstance(rounds, Sequence) or isinstance(rounds, (str, bytes, bytearray)):
            raise AssertionError(f"{scenario['scenario_id']} rounds must be an array")
        if len(rounds) != 2:
            raise AssertionError("each benchmark scenario must contain two rounds")
        for index, round_data in enumerate(rounds):
            if not isinstance(round_data, Mapping):
                raise AssertionError(f"{scenario['scenario_id']} round {index} must be an object")
            label = round_data.get("case", f"round {index}")
            _validate_round_summary(round_data.get("summary"), str(label))

    food_rounds = scenarios["agent-market-perishable-food"]["rounds"]
    if food_rounds[0]["summary"]["counter_offer_rate"] <= 0:
        raise AssertionError("the food haggle case must reach a counter-offer")
    if food_rounds[1]["summary"]["mean_trust_score"] >= food_rounds[0]["summary"]["mean_trust_score"]:
        raise AssertionError("the broken-promise food case must lower mean trust")

    saas_rounds = scenarios["saas-product-proposal-adoption"]["rounds"]
    if saas_rounds[1]["summary"]["acceptance_rate"] <= saas_rounds[0]["summary"]["acceptance_rate"]:
        raise AssertionError("the proof-backed SaaS proposal must increase acceptance")


__all__ = [
    "BENCHMARK_VERSION",
    "DEFAULT_BENCHMARK_SEED",
    "run_empirical_benchmarks",
    "validate_empirical_benchmarks",
]
