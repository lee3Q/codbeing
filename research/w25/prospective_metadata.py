"""Probe synthetic prospective predictions under irrelevant metadata changes."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
from random import Random
from statistics import fmean

from codbeing.research_backtest import REGIMES, SEEDS, evaluate
from codbeing.research_cycle import NoComparableDecisionError, build_model, compare, predict
from .prospective_sensitivity import digest, score

TRAIN_SIZE = 24
HOLDOUT_START = 96
NOISE_RATE = 0.15
TAG_MODES = ("original", "query_only", "universal", "random_half")
ID_MODES = ("original", "reverse", "shuffle")
TAG = "synthetic_irrelevant_marker"


def evidence_variant(records, seed, tag_mode, id_mode):
    ids = [record["id"] for record in records]
    if id_mode == "reverse":
        ids.reverse()
    elif id_mode == "shuffle":
        Random(f"evidence-id:{seed}").shuffle(ids)
    rng = Random(f"evidence-tag:{seed}")
    variant, canonical = [], {}
    for record, key in zip(records, ids, strict=True):
        add_tag = tag_mode == "universal" or (tag_mode == "random_half" and rng.random() < 0.5)
        conditions = [*record["conditions"], TAG] if add_tag else record["conditions"]
        variant.append({**record, "conditions": conditions, "id": key})
        canonical[key] = record["id"]
    return variant, canonical


def query_variants(holdout, seed, tag_mode):
    rng = Random(f"query-tag:{seed}")
    for scenario, predicted_at, actual in holdout:
        add_tag = (tag_mode in ("query_only", "universal")
                   or (tag_mode == "random_half" and rng.random() < 0.5))
        query = {**scenario, "conditions": [*scenario["conditions"], TAG]} if add_tag else scenario
        yield query, predicted_at, actual


def forecasts(records, holdout, seed, tag_mode, id_mode, *, reverse_rows=False):
    variant, canonical = evidence_variant(records, seed, tag_mode, id_mode)
    model = build_model(list(reversed(variant)) if reverse_rows else variant)
    predictions = []
    for query, predicted_at, actual in query_variants(holdout, seed, tag_mode):
        try:
            card = predict(model, query, predicted_at=predicted_at)
        except NoComparableDecisionError:
            predictions.append({"action": None, "evidence": None, "confidence": None, "match": None})
            continue
        match = compare(card, actual)["action_match"]
        predictions.append({
            "action": card["action"], "evidence": canonical[card["evidence_ids"][0]],
            "confidence": card["confidence"], "match": match,
        })
    return predictions


def run(seeds):
    trials = []
    for regime in REGIMES:
        for seed in seeds:
            reference = evaluate(regime, seed, train_size=TRAIN_SIZE, holdout_start=HOLDOUT_START,
                                 noise_rate=NOISE_RATE)
            records = reference["training"]
            decisions = reference["decisions"]
            holdout = [
                (row["scenario"], _issuance(row["actual"]["recorded_at"]), row["actual"])
                for row in decisions
            ]
            baseline = forecasts(records, holdout, seed, "original", "original")
            if [row["match"] for row in baseline] != [row["action_match"] for row in decisions]:
                raise AssertionError("baseline differs from the preceding backtest")
            if baseline != forecasts(records, holdout, seed, "original", "original", reverse_rows=True):
                raise AssertionError("reordering unchanged evidence affected the forecast")
            for tag_mode in TAG_MODES:
                for id_mode in ID_MODES:
                    predictions = baseline if (tag_mode, id_mode) == ("original", "original") else forecasts(
                        records, holdout, seed, tag_mode, id_mode,
                    )
                    if tag_mode == "query_only" and id_mode == "original" and predictions != baseline:
                        raise AssertionError("query-only tag changed the forecast")
                    scores = score(predictions, "match")
                    paired = list(zip(baseline, predictions, strict=True))
                    trials.append({
                        "regime": regime, "seed": seed, "tags": tag_mode, "ids": id_mode,
                        "holdout_sha256": digest(holdout), **scores,
                        "moderate_share": sum(row["confidence"] == "moderate" for row in predictions) / len(paired),
                        "action_flip_share": sum(
                            a["action"] is not None and b["action"] is not None and a["action"] != b["action"]
                            for a, b in paired
                        ) / len(paired),
                        "newly_answered_share": sum(
                            a["action"] is None and b["action"] is not None for a, b in paired
                        ) / len(paired),
                        "evidence_change_share": sum(a["evidence"] != b["evidence"] for a, b in paired) / len(paired),
                        "global_majority": reference["majority_accuracy"],
                        "semantic_conditional_majority": reference["conditional_correct_per_eligible_case"],
                    })
    return {"data_origin": "synthetic", "train_size": TRAIN_SIZE, "holdout_start": HOLDOUT_START,
            "noise_rate": NOISE_RATE, "seeds": list(seeds), "trials": trials}


def _issuance(recorded_at):
    """Recover the generator's fixed one-hour offset, including withheld cases."""
    return (datetime.fromisoformat(recorded_at) - timedelta(hours=1)).isoformat()


GROUP_FIELDS = ("regime", "tags", "ids")
METRICS = (
    "coverage", "correct_per_eligible", "accuracy_on_answered", "moderate_share",
    "action_flip_share", "newly_answered_share", "evidence_change_share",
    "global_majority", "semantic_conditional_majority",
)


def summarize(trials):
    groups = {}
    for row in trials:
        key = tuple(row[field] for field in GROUP_FIELDS)
        groups.setdefault(key, []).append(row)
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
        writer.writerow((*GROUP_FIELDS, "seeds", *METRICS))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
