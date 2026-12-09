"""Run paired synthetic contrasts against the pinned PR #19 checkout."""

from __future__ import annotations

import argparse
import csv
from copy import deepcopy
import json
from pathlib import Path
import statistics
import subprocess
import sys

BRIDGE_HEAD = "674acb2f1c072bf6c7d3126f19dc8292d6406ce2"
SEEDS = (20261130, -7, 0, *range(1, 31), 2**63)
FACTOR_SIGNALS = ("certificate_verified", "information_asymmetry")
OFFER_LEVELS = ("original", "followup")
INTERACTION_ZERO_TOLERANCE = 1e-12
CONTRASTS = {
    "environment_only": ("base", "environment"),
    "offer_only": ("base", "offer"),
    "bundle": ("base", "bundle"),
    "memory_only": ("bundle", "bundle_memory"),
    "placebo": ("base", "placebo"),
}


def metrics(response, selected_ids=None):
    decisions = response["results"]
    if selected_ids is not None:
        decisions = [row for row in decisions if row["persona_id"] in selected_ids]
    summary = {
        f"share_{action}": sum(row["decision"] == action for row in decisions) / len(decisions)
        for action in ("accept", "reject", "counter_offer", "defer", "verify_first", "churn")
    }
    summary["mean_trust"] = statistics.fmean(row["trust_score"] for row in decisions)
    summary["mean_wtp"] = statistics.fmean(row["willingness_to_pay"] for row in decisions)
    return summary


def comparison_design(before, after, design):
    cells = {
        "base": (before["environment"], before["offer"], []),
        "placebo": (before["environment"], before["offer"], []),
    }
    if design == "bundles":
        cells.update({
            "environment": (after["environment"], before["offer"], []),
            "offer": (before["environment"], after["offer"], []),
            "bundle": (after["environment"], after["offer"], []),
        })
        if after["observations"]:
            cells["bundle_memory"] = (after["environment"], after["offer"], after["observations"])
        return cells, CONTRASTS

    contrasts = {"placebo": CONTRASTS["placebo"]}
    before_environment = before["environment"]
    after_environment = after["environment"]
    signals = FACTOR_SIGNALS if design == "factorial" else before_environment
    if design == "factorial" and any(
        before_environment[signal] == after_environment[signal] for signal in FACTOR_SIGNALS
    ):
        raise ValueError("factorial signals must each change between scenarios")
    for offer_level, offer_case in zip(OFFER_LEVELS, (before, after)):
        control = f"{offer_level}_offer_control"
        cells[control] = (before_environment, offer_case["offer"], [])
        for signal in signals:
            replacement = after_environment[signal]
            if replacement == before_environment[signal]:
                continue
            name = f"{offer_level}_offer/{signal}"
            environment = {**before_environment, signal: replacement}
            cells[name] = (environment, offer_case["offer"], [])
            contrasts[name] = (control, name)
        if design == "factorial":
            name = f"{offer_level}_offer/both_signals"
            environment = {
                **before_environment,
                **{signal: after_environment[signal] for signal in FACTOR_SIGNALS},
            }
            cells[name] = (environment, offer_case["offer"], [])
            contrasts[name] = (control, name)
    return cells, contrasts


def factorial_interaction(cell_metrics):
    """Return joint minus individual effects, for paired four-cell results."""
    baseline = cell_metrics["neither"]
    deltas = {}
    for metric in baseline:
        residual = statistics.fsum((
            cell_metrics["both"][metric], -cell_metrics[FACTOR_SIGNALS[0]][metric],
            -cell_metrics[FACTOR_SIGNALS[1]][metric], baseline[metric],
        ))
        deltas[metric] = 0.0 if abs(residual) <= INTERACTION_ZERO_TOLERANCE else residual
    return deltas


def run(seeds, design="bundles"):
    from codbeing.benchmarks import _scenario_cases
    from codbeing.bridge import BRIDGE_PROTOCOL, BRIDGE_VERSION, run_bridge_request

    definitions = list(_scenario_cases())
    rows = []
    contrast_definitions = {}
    response = None
    for scenario in definitions:
        before, after = scenario["rounds"]
        observed_ids = {row["persona_id"] for row in after["observations"]}
        cells, contrasts = comparison_design(before, after, design)
        contrast_definitions[scenario["scenario_id"]] = contrasts
        for stochastic in (False, True):
            for seed in seeds:
                request = {
                    "protocol": BRIDGE_PROTOCOL,
                    "version": BRIDGE_VERSION,
                    "operation": "cohort_round",
                    "cohort_id": scenario["scenario_id"],
                    "seed": seed,
                    "round_index": 0,
                    "stochastic": stochastic,
                }
                first = run_bridge_request({
                    **request, "environment": before["environment"], "offer": before["offer"],
                })
                cases = {}
                for name, (environment, offer, observations) in cells.items():
                    response = run_bridge_request({
                        **request,
                        "cohort": deepcopy(first["cohort"]),
                        "round_index": 1,
                        "environment": environment,
                        "offer": offer,
                        "observations": observations,
                    })
                    cases[name] = response
                if cases["base"] != cases["placebo"]:
                    raise AssertionError("identical placebo requests diverged")
                row_context = {
                    "scenario": scenario["scenario_id"], "stochastic": stochastic, "seed": seed,
                }
                for contrast, (control, treatment) in contrasts.items():
                    if treatment not in cases:
                        continue
                    groups = {"cohort": None}
                    if contrast == "memory_only":
                        groups["observed_personas"] = observed_ids
                        all_ids = {item["persona_id"] for item in cases[control]["results"]}
                        groups["other_personas"] = all_ids - observed_ids
                    for group, ids in groups.items():
                        baseline = metrics(cases[control], ids)
                        variant = metrics(cases[treatment], ids)
                        rows.append({
                            **row_context, "contrast": contrast, "group": group,
                            "control": baseline, "treatment": variant,
                            "delta": {metric: variant[metric] - baseline[metric] for metric in baseline},
                        })
                if design == "factorial":
                    for level in OFFER_LEVELS:
                        offer = f"{level}_offer"
                        cell_metrics = {
                            "neither": metrics(cases[f"{offer}_control"]),
                            **{signal: metrics(cases[f"{offer}/{signal}"]) for signal in FACTOR_SIGNALS},
                            "both": metrics(cases[f"{offer}/both_signals"]),
                        }
                        rows.append({
                            **row_context, "contrast": f"{offer}/interaction", "group": "cohort",
                            "cells": cell_metrics, "delta": factorial_interaction(cell_metrics),
                        })
    report = {
        "data_origin": "synthetic",
        "bridge_revision": BRIDGE_HEAD,
        "bridge_model_version": response["model_version"],
        "seeds": list(seeds),
        "inputs": definitions,
        "contrasts": CONTRASTS,
        "rows": rows,
    }
    if design != "bundles":
        report["design"] = design
        report["contrasts"] = contrast_definitions
    if design == "factorial":
        report["interaction"] = {
            "signals": FACTOR_SIGNALS, "formula": "both - first - second + neither",
            "zero_tolerance": INTERACTION_ZERO_TOLERANCE,
        }
    return report


def summarize(rows):
    groups = {}
    for row in rows:
        for metric, delta in row["delta"].items():
            key = (row["scenario"], row["stochastic"], row["contrast"], row["group"], metric)
            groups.setdefault(key, []).append(delta)
    for key, values in sorted(groups.items()):
        yield (*key, len(values), statistics.fmean(values), min(values), max(values),
               sum(value > 0 for value in values), sum(value < 0 for value in values))


def activate_bridge(checkout: Path) -> None:
    checkout = checkout.resolve()
    head = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output(
        ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=all"], text=True
    )
    if head != BRIDGE_HEAD or dirty:
        raise ValueError(f"bridge checkout must be clean at {BRIDGE_HEAD}")
    # The comparison uses PR #19 only in a detached reference checkout.
    sys.path.insert(0, str(checkout))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge-checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new result directory")
    parser.add_argument("--design", choices=("bundles", "single-signal", "factorial"), default="bundles")
    parser.add_argument("--seed", action="append", type=int, dest="seeds")
    args = parser.parse_args()
    seeds = args.seeds or SEEDS
    if len(seeds) != len(set(seeds)):
        parser.error("seeds must be unique")
    try:
        activate_bridge(args.bridge_checkout)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        parser.error(str(error))
    report = run(seeds, args.design)
    serialized = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    args.output.mkdir(parents=True, mode=0o700)
    (args.output / "paired.json").write_text(serialized, encoding="utf-8")
    with (args.output / "summary.csv").open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(("scenario", "stochastic", "contrast", "group", "metric", "seeds",
                         "mean_delta", "min_delta", "max_delta", "positive_seeds", "negative_seeds"))
        writer.writerows(summarize(report["rows"]))


if __name__ == "__main__":
    main()
