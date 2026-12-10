"""Evaluate synthetic forecasts when some outcome labels are never observed."""

from __future__ import annotations

import argparse
import csv
from itertools import product
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import SEEDS
from .prospective_missingness import DELAY, HIDDEN_COUNTS, KEYS, MECHANISMS, withheld_steps
from .prospective_sensitivity import digest, score
from .prospective_sequential import PHASES, POLICIES, REGIMES, TRAIN_SIZE, forecast, generate

METRICS = (
    "coverage", "visible_accuracy_on_answered", "oracle_accuracy_on_answered",
    "visible_correct_per_eligible", "oracle_correct_per_eligible",
    "lower_bound", "upper_bound", "all_hidden_upper_bound",
)


def evaluate(predictions, observed_actions):
    """Known roster with a fixed prediction and optional outcome per case."""
    visible = answered_visible = answered_hidden = correct = 0
    for prediction, actual in zip(predictions, observed_actions, strict=True):
        if actual is None:
            answered_hidden += prediction is not None
        else:
            visible += 1
            if prediction is not None:
                answered_visible += 1
                correct += prediction == actual
    eligible = len(predictions)
    if not eligible:
        raise ValueError("cannot evaluate an empty roster")
    return {
        "visible": visible,
        "answered_visible": answered_visible,
        "answered_hidden": answered_hidden,
        "visible_accuracy_on_answered": correct / answered_visible if answered_visible else None,
        "visible_correct_per_eligible": correct / visible if visible else None,
        "lower_bound": correct / eligible,
        "upper_bound": (correct + answered_hidden) / eligible,
        "all_hidden_upper_bound": (correct + eligible - visible) / eligible,
    }


def run(seeds):
    trials = []
    settings = [(0, "complete"), *product(HIDDEN_COUNTS[1:], MECHANISMS)]
    for regime, seed in product(REGIMES, seeds):
        cases = generate(regime, seed)
        holdout = cases[TRAIN_SIZE:]
        input_hash = digest([(case.step, case.tag, case.action) for case in cases])
        for count, mechanism in settings:
            hidden = withheld_steps(cases, seed, count, mechanism) if count else set()
            available = [case for case in cases if case.step not in hidden]
            observed = [case.action if case.step not in hidden else None for case in holdout]
            for policy in POLICIES:
                predictions = [forecast(available, query, policy, DELAY) for query in holdout]
                for phase, (start, end) in PHASES.items():
                    rows = predictions[start:end]
                    actions = [row["action"] for row in rows]
                    evaluation = evaluate(actions, observed[start:end])
                    oracle = score([
                        {"match": None if action is None else action == case.action}
                        for action, case in zip(actions, holdout[start:end], strict=True)
                    ], "match")
                    truth = oracle["correct_per_eligible"]
                    if not evaluation["lower_bound"] <= truth <= evaluation["upper_bound"]:
                        raise AssertionError("oracle score outside the observable bounds")
                    if count == 0 and evaluation["lower_bound"] != evaluation["upper_bound"]:
                        raise AssertionError("complete-label control has a nonzero bound width")
                    trials.append({
                        "regime": regime, "seed": seed, "hidden_per_block": count,
                        "mechanism": mechanism, "policy": policy, "phase": phase,
                        "input_sha256": input_hash, "forecasts_sha256": digest(rows),
                        "eligible": len(rows), "coverage": oracle["coverage"],
                        "oracle_correct_per_eligible": truth,
                        "oracle_accuracy_on_answered": oracle["accuracy_on_answered"],
                        **evaluation,
                    })
    return {"data_origin": "synthetic", "seeds": list(seeds), "trials": trials}


def summarize(trials):
    groups = {}
    for row in trials:
        key = tuple(row[field] for field in KEYS)
        groups.setdefault(key, []).append(row)
    for key, rows in sorted(groups.items()):
        means = []
        for metric in METRICS:
            values = [row[metric] for row in rows if row[metric] is not None]
            means.append(round(fmean(values), 9) if values else None)
        defined_answered = sum(row["visible_accuracy_on_answered"] is not None for row in rows)
        yield (*key, len(rows), defined_answered, *means)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new result directory")
    parser.add_argument("--seed", type=int, action="append", dest="seeds")
    args = parser.parse_args()
    seeds = args.seeds or SEEDS
    if len(seeds) != len(set(seeds)):
        parser.error("seeds must be unique")
    report = run(seeds)
    args.output.mkdir(parents=True, mode=0o700)
    with (args.output / "trials.json").open("x", encoding="utf-8") as output:
        json.dump(report, output, separators=(",", ":"), allow_nan=False)
        output.write("\n")
    with (args.output / "summary.csv").open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow((*KEYS, "seeds", "seeds_with_visible_answered", *METRICS))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
