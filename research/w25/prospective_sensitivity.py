"""Measure synthetic forecast sensitivity with a shared chronological holdout."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import REGIMES, SEEDS, TEST_SIZE, evaluate

TRAIN_SIZES = (4, 24, 96)
NOISE_RATES = (0, 0.15, 0.30)
HOLDOUT_START = max(TRAIN_SIZES)
RULES = {
    "single_case": "action_match",
    "global_majority": "majority_match",
    "conditional_majority": "conditional_majority_match",
}
METRICS = ("coverage", "correct_per_eligible", "accuracy_on_answered")


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def score(decisions, field):
    eligible = len(decisions)
    answered = sum(row[field] is not None for row in decisions)
    correct = sum(row[field] is True for row in decisions)
    return {
        "coverage": answered / eligible,
        "correct_per_eligible": correct / eligible,
        "accuracy_on_answered": correct / answered if answered else None,
    }


def run(seeds):
    trials = []
    for regime in REGIMES:
        for seed in seeds:
            stationary_control = {}
            for noise in NOISE_RATES:
                reference = evaluate(regime, seed, train_size=HOLDOUT_START,
                                     noise_rate=noise, holdout_start=HOLDOUT_START)
                holdout = [(row["scenario"], row["actual"]) for row in reference["decisions"]]
                for train_size in TRAIN_SIZES:
                    trial = reference if train_size == HOLDOUT_START else evaluate(
                        regime, seed, train_size=train_size, noise_rate=noise, holdout_start=HOLDOUT_START,
                    )
                    rows = trial["decisions"]
                    training = trial["training"]
                    if training != reference["training"][-train_size:]:
                        raise AssertionError("training window is not nested")
                    if [(row["scenario"], row["actual"]) for row in rows] != holdout:
                        raise AssertionError("holdout changed across training windows")
                    ids = {row["id"] for row in training}
                    if ids & {row["scenario"]["id"] for row in rows}:
                        raise AssertionError("a holdout case leaked into the training window")
                    for row in rows:
                        card = row["prediction"]
                        if card and (not set(card["evidence_ids"]) <= ids
                                     or card["predicted_at"] >= row["actual"]["recorded_at"]):
                            raise AssertionError("forecast references later evidence or outcome")
                    block = {
                        "regime": regime, "seed": seed, "train_size": train_size,
                        "training_sha256": digest(training), "holdout_sha256": digest(holdout),
                        "scores": {rule: score(rows, field) for rule, field in RULES.items()},
                    }
                    if regime == "stationary_no_signal":
                        if stationary_control.setdefault(train_size, block) != block:
                            raise AssertionError("irrelevant noise changed the stationary control")
                    trials.append({**block, "noise": noise})
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "training_sizes": TRAIN_SIZES,
        "noise_rates": NOISE_RATES, "holdout_start_index": HOLDOUT_START,
        "holdout_cases_per_seed": TEST_SIZE, "trials": trials,
    }


def summarize(trials):
    groups = {}
    for row in trials:
        key = row["regime"], row["noise"], row["train_size"]
        groups.setdefault(key, []).append(row["scores"])
    for key, scores in sorted(groups.items()):
        means = []
        for rule in RULES:
            for metric in METRICS:
                values = [entry[rule][metric] for entry in scores if entry[rule][metric] is not None]
                means.append(fmean(values) if values else None)
        single_vs_conditional = [
            entry["single_case"]["correct_per_eligible"] - entry["conditional_majority"]["correct_per_eligible"]
            for entry in scores
        ]
        yield (*key, len(scores), *means, min(single_vs_conditional), max(single_vs_conditional),
               sum(value > 0 for value in single_vs_conditional),
               sum(value < 0 for value in single_vs_conditional))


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
    (args.output / "trials.json").write_text(
        json.dumps(report, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8",
    )
    with (args.output / "summary.csv").open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow((
            "regime", "noise", "train_size", "seeds",
            *(f"{rule}_{metric}" for rule in RULES for metric in METRICS),
            "single_minus_conditional_min", "single_minus_conditional_max",
            "single_wins", "conditional_wins",
        ))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
