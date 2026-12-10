"""Compare research-only evidence gates on fixed synthetic forecasts."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import REGIMES, SEEDS, evaluate
from .prospective_metadata import (
    HOLDOUT_START, ID_MODES, NOISE_RATE, TAG_MODES, TRAIN_SIZE, _issuance,
    evidence_variant, forecasts, query_variants,
)
from .prospective_sensitivity import digest, score

SEMANTIC_TAGS = frozenset(("favorable", "unfavorable"))
RULES = ("existing", "semantic_tags", "tie_consensus", "both_gates")


def top_action_votes(records, conditions, allowed=None):
    tags = set(conditions)
    if allowed is not None:
        tags &= allowed
    best = 0
    votes = Counter()
    for row in records:
        overlap = len(tags.intersection(row["conditions"]))
        if overlap > best:
            best = overlap
            votes = Counter({row["action"]: 1})
        elif overlap == best and overlap > 0:
            votes[row["action"]] += 1
    return votes


def consensus(records, conditions, allowed=None):
    votes = top_action_votes(records, conditions, allowed)
    if not votes:
        return None, "no_overlap"
    if len(votes) > 1:
        return None, "conflicting_top_actions"
    return next(iter(votes)), "answered"


def single_case(records, holdout, seed, tag_mode, id_mode):
    source = forecasts(records, holdout, seed, tag_mode, id_mode)
    return [(item["action"], "answered" if item["action"] is not None else "no_overlap")
            for item in source]


def run(seeds):
    trials = []
    for regime in REGIMES:
        for seed in seeds:
            reference = evaluate(regime, seed, train_size=TRAIN_SIZE, noise_rate=NOISE_RATE,
                                 holdout_start=HOLDOUT_START)
            records = reference["training"]
            holdout = [(r["scenario"], _issuance(r["actual"]["recorded_at"]), r["actual"])
                       for r in reference["decisions"]]
            fixed_holdout = digest(holdout)
            reference_predictions = {}
            for tag_mode in TAG_MODES:
                for id_mode in ID_MODES:
                    variant, _ = evidence_variant(records, seed, tag_mode, id_mode)
                    queries = list(query_variants(holdout, seed, tag_mode))
                    by_rule = {
                        "existing": single_case(records, holdout, seed, tag_mode, id_mode),
                        # Original fixture tags omit the synthetic nuisance marker.
                        "semantic_tags": single_case(records, holdout, seed, "original", id_mode),
                        "tie_consensus": [consensus(variant, q["conditions"]) for q, _, _ in queries],
                        "both_gates": [consensus(variant, q["conditions"], SEMANTIC_TAGS)
                                       for q, _, _ in queries],
                    }
                    for rule, predictions in by_rule.items():
                        original = reference_predictions.setdefault(rule, predictions)
                        if rule == "both_gates" and original != predictions:
                            raise AssertionError("combined rule changed under irrelevant metadata")
                        rows = [{"match": None if action is None else action == actual["action"]}
                                for (action, _), (_, _, actual) in zip(predictions, holdout, strict=True)]
                        trials.append({
                            "regime": regime, "seed": seed, "tags": tag_mode, "ids": id_mode,
                            "rule": rule, "holdout_sha256": fixed_holdout, **score(rows, "match"),
                            "action_or_abstention_change": sum(
                                old[0] != new[0] for old, new in zip(original, predictions, strict=True)
                            ) / len(holdout),
                            "no_overlap_share": sum(status == "no_overlap"
                                                    for _, status in predictions) / len(holdout),
                            "conflict_share": sum(status == "conflicting_top_actions"
                                                  for _, status in predictions) / len(holdout),
                            "global_majority": reference["majority_accuracy"],
                            "semantic_conditional_majority": reference["conditional_correct_per_eligible_case"],
                        })
    return {"data_origin": "synthetic", "seeds": list(seeds), "noise_rate": NOISE_RATE,
            "train_size": TRAIN_SIZE, "holdout_start": HOLDOUT_START, "trials": trials}


FIELDS = ("regime", "tags", "ids", "rule")
METRICS = ("coverage", "correct_per_eligible", "accuracy_on_answered",
           "action_or_abstention_change", "no_overlap_share", "conflict_share",
           "global_majority", "semantic_conditional_majority")


def summarize(trials):
    groups = {}
    for row in trials:
        key = tuple(row[field] for field in FIELDS)
        groups.setdefault(key, []).append(row)
    for key, rows in sorted(groups.items()):
        values = []
        for metric in METRICS:
            available = [row[metric] for row in rows if row[metric] is not None]
            values.append(round(fmean(available), 9) if available else None)
        yield (*key, len(rows), *values)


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
