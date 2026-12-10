"""Sweep fixed vote and support thresholds on synthetic prospective evidence."""

from __future__ import annotations

import argparse
import csv
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import REGIMES, SEEDS, evaluate
from .prospective_gates import SEMANTIC_TAGS, top_action_votes
from .prospective_metadata import (
    HOLDOUT_START, ID_MODES, NOISE_RATE, TAG_MODES, TRAIN_SIZE, _issuance,
    evidence_variant, query_variants,
)
from .prospective_sensitivity import digest, score

AGREEMENT = (Fraction(1, 2), Fraction(2, 3), Fraction(3, 4), Fraction(1))
SUPPORT = (1, 8, 16)


def choose(votes, threshold, min_support):
    total = sum(votes.values())
    if not total:
        return None, "no_overlap"
    if total < min_support:
        return None, "insufficient_support"
    top = votes.most_common(2)
    action, count = top[0]
    if len(top) == 2 and top[1][1] == count:
        return None, "tied_votes"
    if Fraction(count, total) < threshold:
        return None, "below_threshold"
    return action, "answered"


def run(seeds):
    trials = []
    control_comparisons = 0
    for regime, seed in product(REGIMES, seeds):
        reference = evaluate(regime, seed, train_size=TRAIN_SIZE, noise_rate=NOISE_RATE,
                             holdout_start=HOLDOUT_START)
        records = reference["training"]
        holdout = [(row["scenario"], _issuance(row["actual"]["recorded_at"]), row["actual"])
                   for row in reference["decisions"]]
        pristine = [top_action_votes(records, query["conditions"], SEMANTIC_TAGS)
                    for query, _, _ in holdout]
        for tag_mode, id_mode in product(TAG_MODES, ID_MODES):
            variant, _ = evidence_variant(records, seed, tag_mode, id_mode)
            queries = query_variants(holdout, seed, tag_mode)
            current = [top_action_votes(variant, query["conditions"], SEMANTIC_TAGS)
                       for query, _, _ in queries]
            if current != pristine:
                raise AssertionError("metadata changed vote counts")
            control_comparisons += 1
        holdout_sha = digest(holdout)
        for threshold, min_support in product(AGREEMENT, SUPPORT):
            predictions = [choose(votes, threshold, min_support) for votes in pristine]
            rows = [
                {"match": None if action is None else action == actual["action"]}
                for (action, _), (_, _, actual) in zip(predictions, holdout, strict=True)
            ]
            trials.append({
                "regime": regime, "seed": seed, "agreement": str(threshold),
                "min_support": min_support, "holdout_sha256": holdout_sha, **score(rows, "match"),
                "outcome_counts": {status: sum(result == status for _, result in predictions)
                                   for status in ("answered", "no_overlap", "insufficient_support",
                                                  "tied_votes", "below_threshold")},
                "existing_correct_per_eligible": reference["correct_per_eligible_case"],
                "semantic_conditional_majority": reference["conditional_correct_per_eligible_case"],
            })
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "noise_rate": NOISE_RATE,
        "train_size": TRAIN_SIZE, "holdout_start": HOLDOUT_START,
        "metadata_control_comparisons": control_comparisons, "trials": trials,
    }


FIELDS = ("regime", "agreement", "min_support")
METRICS = ("coverage", "correct_per_eligible", "accuracy_on_answered",
           "existing_correct_per_eligible", "semantic_conditional_majority")


def summarize(trials):
    groups = {}
    for trial in trials:
        key = tuple(trial[field] for field in FIELDS)
        groups.setdefault(key, []).append(trial)
    for key, rows in sorted(groups.items()):
        means = []
        for metric in METRICS:
            values = [row[metric] for row in rows if row[metric] is not None]
            means.append(round(fmean(values), 9) if values else None)
        yield (*key, len(rows), *means)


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
        writer.writerow((*FIELDS, "seeds", *METRICS))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
