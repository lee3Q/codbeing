from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from codbeing.benchmarks import (
    DEFAULT_BENCHMARK_SEED,
    run_empirical_benchmarks,
    validate_empirical_benchmarks,
)


def test_empirical_scenarios_are_seed_replayable_and_cover_both_domains() -> None:
    first = run_empirical_benchmarks(DEFAULT_BENCHMARK_SEED)
    second = run_empirical_benchmarks(DEFAULT_BENCHMARK_SEED)

    assert first == second
    validate_empirical_benchmarks(first)
    assert {scenario["domain"] for scenario in first["scenarios"]} == {
        "Agent Market",
        "SaaS/product proposal",
    }


@pytest.mark.parametrize("seed", [0, -7, 2**63])
def test_boundary_seeds_keep_all_metrics_finite_and_bounded(seed: int) -> None:
    report = run_empirical_benchmarks(seed)
    validate_empirical_benchmarks(report)
    for scenario in report["scenarios"]:
        for round_data in scenario["rounds"]:
            summary = round_data["summary"]
            assert sum(summary["decision_counts"].values()) == 30
            assert 0.0 <= summary["acceptance_rate"] <= 1.0
            assert 0.0 <= summary["counter_offer_rate"] <= 1.0
            assert 0.0 <= summary["verification_rate"] <= 1.0
            json.dumps(report, allow_nan=False)


def test_benchmark_cli_emits_strict_json() -> None:
    script = Path(__file__).parents[1] / "scripts" / "run_empirical_benchmarks.py"
    completed = subprocess.run(
        [sys.executable, str(script), "--seed", "0", "--check-replay"],
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(completed.stdout)
    validate_empirical_benchmarks(report)


def test_benchmark_validation_rejects_nonfinite_metrics() -> None:
    report = copy.deepcopy(run_empirical_benchmarks())
    report["scenarios"][0]["rounds"][0]["summary"]["mean_trust_score"] = float("nan")
    with pytest.raises(AssertionError, match="non-finite"):
        validate_empirical_benchmarks(report)


def test_benchmark_validation_rejects_integer_overflow_as_invalid_metric() -> None:
    report = copy.deepcopy(run_empirical_benchmarks())
    report["scenarios"][0]["rounds"][0]["summary"]["mean_trust_score"] = 10**10000
    with pytest.raises(AssertionError, match="must be finite"):
        validate_empirical_benchmarks(report)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("scenarios", {}, "scenarios must be an array"),
        ("scenarios", [{}], "scenario 0 must have a non-empty scenario_id"),
    ],
)
def test_benchmark_validation_reports_malformed_structure(field, value, message) -> None:
    report = run_empirical_benchmarks()
    report[field] = value
    with pytest.raises(AssertionError, match=message):
        validate_empirical_benchmarks(report)


@pytest.mark.parametrize("invalid_report", [None, [], "benchmark"])
def test_benchmark_validation_rejects_non_object_reports(invalid_report) -> None:
    with pytest.raises(AssertionError, match="benchmark report must be an object"):
        validate_empirical_benchmarks(invalid_report)
