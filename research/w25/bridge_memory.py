"""Compare synthetic Human30 memory effects after one observation."""

from __future__ import annotations

import argparse
import csv
from copy import deepcopy
import json
from pathlib import Path
from random import Random
from statistics import fmean
from subprocess import CalledProcessError

from .bridge_factors import BRIDGE_HEAD, SEEDS, activate_bridge, metrics

EXPOSURES = (2, 15, 30)
LAGS = (1, 2, 4)
EVENTS = {
    "promise": (True, False),
    "defect": (False, True),
    "both": (True, True),
    "clean": (False, False),
}
FOLLOWUPS = ("no_report", "clean_report")
OBSERVED_METRICS = (
    "mean_trust", "share_accept", "share_verify_first", "share_churn",
    "broken_promise_memory", "defect_memory",
)


def reports(ids, event):
    promise, defect = EVENTS[event]
    return [{"persona_id": pid, "promise_broken": promise, "defect_observed": defect}
            for pid in ids]


def trajectory(step, initial, first_reports, later_reports):
    current = initial
    by_lag = {}
    for lag in range(1, max(LAGS) + 1):
        current = step(current["cohort"], lag, first_reports if lag == 1 else later_reports)
        if lag in LAGS:
            by_lag[lag] = current
    return by_lag


def subset_metrics(response, ids=None):
    values = metrics(response, ids)
    memories = [row for row in response["cohort"]["memories"]
                if ids is None or row["persona_id"] in ids]
    for key in ("broken_promise_memory", "defect_memory"):
        values[key] = fmean(memory[key] for memory in memories)
    return {key: values[key] for key in OBSERVED_METRICS}


def by_persona(response):
    return {
        row["persona_id"]: (row, memory)
        for row, memory in zip(response["results"], response["cohort"]["memories"], strict=True)
        if row["persona_id"] == memory["persona_id"]
    }


def run_block(step, initial, seed, context):
    ids = sorted(row["persona_id"] for row in initial["results"])
    if len(ids) != EXPOSURES[-1] or len(set(ids)) != len(ids):
        raise AssertionError("expected 30 unique personas")
    Random(seed).shuffle(ids)
    control = trajectory(step, initial, [], [])
    clean_control = trajectory(step, initial, reports(ids, "clean"), reports(ids, "clean"))
    if clean_control != control:
        raise AssertionError("clean-report placebo changed a neutral cohort")
    baseline_personas = {lag: by_persona(response) for lag, response in control.items()}
    rows = []
    for count in EXPOSURES:
        selected = ids[:count]
        ids_set = set(selected)
        others = ids[count:]
        for event in ("promise", "defect", "both"):
            first = reports(selected, event)
            clean = reports(selected, "clean")
            for followup in FOLLOWUPS:
                branch = trajectory(step, initial, first, clean if followup == "clean_report" else [])
                for lag, response in branch.items():
                    actual = by_persona(response)
                    baseline = baseline_personas[lag]
                    if actual.keys() != baseline.keys() or len(actual) != len(ids):
                        raise AssertionError("persona pairing changed")
                    if any(actual[pid] != baseline[pid] for pid in others):
                        raise AssertionError("observation affected an unexposed persona")
                    for group, included in (("cohort", None), ("exposed", ids_set)):
                        before = subset_metrics(control[lag], included)
                        after = subset_metrics(response, included)
                        rows.append({
                            **context, "exposure": count, "event": event, "followup": followup,
                            "lag": lag, "group": group, "selected_personas": selected,
                            "control": before, "treatment": after,
                            "delta": {key: after[key] - before[key] for key in OBSERVED_METRICS},
                        })
    return rows


def run(seeds):
    from codbeing.benchmarks import _scenario_cases
    from codbeing.bridge import BRIDGE_PROTOCOL, BRIDGE_VERSION, run_bridge_request

    definitions = list(_scenario_cases())
    rows = []
    for scenario in definitions:
        before, fixed = scenario["rounds"]
        for stochastic in (False, True):
            for seed in seeds:
                context = {"scenario": scenario["scenario_id"], "stochastic": stochastic, "seed": seed}
                request = {
                    "protocol": BRIDGE_PROTOCOL, "version": BRIDGE_VERSION,
                    "operation": "cohort_round", "cohort_id": scenario["scenario_id"],
                    "seed": seed, "stochastic": stochastic,
                }
                initial = run_bridge_request({
                    **request, "round_index": 0, "environment": before["environment"],
                    "offer": before["offer"], "observations": [],
                })

                def step(cohort, lag, observations):
                    return run_bridge_request({
                        **request, "cohort": deepcopy(cohort), "round_index": lag,
                        "environment": fixed["environment"], "offer": fixed["offer"],
                        "observations": observations,
                    })

                rows.extend(run_block(step, initial, seed, context))
    return {
        "data_origin": "synthetic", "bridge_revision": BRIDGE_HEAD,
        "bridge_model_version": initial["model_version"], "seeds": list(seeds),
        "inputs": definitions, "exposures": [0, *EXPOSURES], "lags": LAGS,
        "events": EVENTS, "followups": FOLLOWUPS, "rows": rows,
        "passed_placebo_blocks": len(definitions) * 2 * len(seeds),
    }


SUMMARY_KEY = ("scenario", "stochastic", "exposure", "event", "followup", "lag", "group")


def summarize(rows):
    groups = {}
    for row in rows:
        key = tuple(row[field] for field in SUMMARY_KEY)
        groups.setdefault(key, []).append(row)
    for key, group in sorted(groups.items()):
        means = [round(fmean(row["delta"][metric] for row in group), 9) for metric in OBSERVED_METRICS]
        acceptance = [row["delta"]["share_accept"] for row in group]
        yield (*key, len(group), *means, round(min(acceptance), 9), round(max(acceptance), 9),
               sum(value > 0 for value in acceptance), sum(value < 0 for value in acceptance))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge-checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new result directory")
    parser.add_argument("--seed", action="append", type=int, dest="seeds")
    args = parser.parse_args()
    seeds = args.seeds or SEEDS
    if len(seeds) != len(set(seeds)):
        parser.error("seeds must be unique")
    try:
        activate_bridge(args.bridge_checkout)
    except (OSError, CalledProcessError, ValueError) as error:
        parser.error(str(error))

    report = run(seeds)
    args.output.mkdir(parents=True, mode=0o700)
    with (args.output / "paired.json").open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        output.write("\n")
    with (args.output / "summary.csv").open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow((*SUMMARY_KEY, "seeds", *(f"delta_{metric}" for metric in OBSERVED_METRICS),
                         "min_delta_accept", "max_delta_accept", "positive_seeds", "negative_seeds"))
        writer.writerows(summarize(report["rows"]))


if __name__ == "__main__":
    main()
