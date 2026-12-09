"""Benchmark the prospective choice rule on synthetic temporal holdouts."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
from statistics import fmean

from .research_cycle import NoComparableDecisionError, build_model, compare, predict

SEEDS = tuple(range(32))
REGIMES = ("persistent_signal", "stationary_no_signal", "reversed_signal", "unseen_context")
CHOICES = ("take_offer", "skip_offer")
TRAIN_SIZE = 24
TEST_SIZE = 32
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def most_common(counts):
    return min(CHOICES, key=lambda action: (-counts[action], action))


def evaluate(
    regime: str, seed: int, *, train_size: int = TRAIN_SIZE, noise_rate: float = 0.15,
    holdout_start: int | None = None,
) -> dict:
    split = train_size if holdout_start is None else holdout_start
    if train_size <= 0 or train_size > split:
        raise ValueError("training window must be positive and end before the holdout")
    if not 0 <= noise_rate <= 1:
        raise ValueError("noise rate must be between zero and one")
    rng = random.Random(seed)
    histories = []
    held_out = []
    for index in range(split + TEST_SIZE):
        strong_signal = rng.random() < 0.5
        noise = rng.random() < noise_rate
        baseline_accepts = rng.random() < 0.75
        if index < split - train_size:
            continue
        training = index < split
        known_tag = "favorable" if strong_signal else "unfavorable"
        tag = "new_domain" if not training and regime == "unseen_context" else known_tag
        if regime == "stationary_no_signal":
            accept = baseline_accepts
        else:
            accept = strong_signal ^ noise ^ (not training and regime == "reversed_signal")
        action, alternative = CHOICES[::1 if accept else -1]
        scenario = {
            "id": f"d{index:03d}",
            "situation": "Fictional reversible decision",
            "conditions": [tag],
        }
        if training:
            histories.append({
                **scenario,
                "source_type": "direct_decision",
                "action": action,
                "reason": "Synthetic training choice",
                "pressure": "Synthetic pressure",
                "alternatives": [alternative],
            })
        else:
            predicted_at = EPOCH + timedelta(days=index)
            held_out.append((scenario, predicted_at.isoformat(), {
                "scenario_id": scenario["id"],
                "recorded_at": (predicted_at + timedelta(hours=1)).isoformat(),
                "action": action,
                "reason": "Synthetic outcome from the prespecified generator",
            }))

    model = build_model(histories)
    counts = Counter(item["action"] for item in histories)
    majority = most_common(counts)
    by_condition = {
        tag: Counter(item["action"] for item in histories if tag in item["conditions"])
        for tag in {item["conditions"][0] for item in histories}
    }
    decisions = []
    for scenario, predicted_at, actual in held_out:
        majority_match = majority == actual["action"]
        nearest_counts = by_condition.get(scenario["conditions"][0])
        conditional_action = most_common(nearest_counts) if nearest_counts else None
        conditional_match = (
            conditional_action == actual["action"] if conditional_action is not None else None
        )
        try:
            card = predict(model, scenario, predicted_at=predicted_at)
        except NoComparableDecisionError:
            decisions.append({
                "scenario": scenario, "actual": actual, "prediction": None,
                "majority_match": majority_match, "action_match": None,
                "conditional_majority_match": conditional_match,
                "withheld_reason": "no comparable condition in the training snapshot",
            })
            continue
        comparison = compare(card, actual)
        decisions.append({
            "scenario": scenario, "actual": actual, "prediction": card,
            "majority_match": majority_match, "action_match": comparison["action_match"],
            "conditional_majority_match": conditional_match,
        })
    answered = [row for row in decisions if row["action_match"] is not None]
    correct = sum(row["action_match"] for row in answered)
    return {
        "seed": seed,
        "regime": regime,
        "model_id": model["model_id"],
        "training": histories,
        "majority_action": majority,
        "coverage": len(answered) / TEST_SIZE,
        "accuracy_on_answered": correct / len(answered) if answered else None,
        "correct_per_eligible_case": correct / TEST_SIZE,
        "majority_accuracy": sum(row["majority_match"] for row in decisions) / TEST_SIZE,
        "conditional_correct_per_eligible_case": sum(
            row["conditional_majority_match"] is True for row in decisions
        ) / TEST_SIZE,
        "majority_accuracy_on_answered": fmean(row["majority_match"] for row in answered) if answered else None,
        "decisions": decisions,
    }


def run(seeds=SEEDS):
    seeds = tuple(seeds)
    if not seeds or len(seeds) != len(set(seeds)):
        raise ValueError("at least one unique seed is required")
    trials = [evaluate(regime, seed) for regime in REGIMES for seed in seeds]
    summary = {}
    for regime in REGIMES:
        rows = [row for row in trials if row["regime"] == regime]
        fields = ("coverage", "accuracy_on_answered", "correct_per_eligible_case",
                  "majority_accuracy", "majority_accuracy_on_answered",
                  "conditional_correct_per_eligible_case")
        summary[regime] = {}
        for field in fields:
            values = [row[field] for row in rows if row[field] is not None]
            summary[regime][field] = fmean(values) if values else None
        paired = [row["correct_per_eligible_case"] - row["majority_accuracy"] for row in rows]
        summary[regime]["paired_delta_min"] = min(paired)
        summary[regime]["paired_delta_max"] = max(paired)
    return {
        "data_origin": "synthetic",
        "seeds": list(seeds),
        "training_cases_per_seed": TRAIN_SIZE,
        "eligible_cases_per_seed": TEST_SIZE,
        "summary": summary,
        "trials": trials,
    }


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
    for name, data in (("summary.json", report["summary"]), ("trials.json", report)):
        (args.output / name).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
