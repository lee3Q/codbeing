"""Compare distributed omissions with contiguous synthetic outcome logging outages."""

from __future__ import annotations

import argparse
import csv
from itertools import combinations, product
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import SEEDS
from .prospective_missingness import BLOCK_SIZE, DELAY, withheld_steps
from .prospective_rankings import paired_bounds, rank
from .prospective_sensitivity import digest
from .prospective_sequential import HORIZON, POLICIES, REGIMES, TRAIN_SIZE, forecast, generate

CHANGE_STEP = 32
OUTAGE_LENGTH = 24
STARTS = {"before": 8, "across": 20, "after": 32}
MASKS = ("complete", "distributed", *STARTS)
PHASES = {"all": (0, HORIZON), "before": (0, 32), "transition": (32, 56), "later": (56, HORIZON)}


def missing_steps(cases, seed, mask):
    if mask == "complete":
        return set()
    if mask == "distributed":
        count = OUTAGE_LENGTH * BLOCK_SIZE // HORIZON
        return withheld_steps(cases, seed, count, "random")
    start = STARTS[mask]
    return set(range(start, start + OUTAGE_LENGTH))


def run(seeds):
    scores, pairs = [], []
    checked_forecasts = frozen_controls = 0
    for regime, seed in product(REGIMES, seeds):
        cases = generate(regime, seed, change_step=CHANGE_STEP)
        holdout = cases[TRAIN_SIZE:]
        truth = [case.action for case in holdout]
        input_digest = digest([(case.step, case.tag, case.action) for case in cases])
        frozen = [forecast(cases, case, "frozen", DELAY) for case in holdout]
        for mask in MASKS:
            hidden = missing_steps(cases, seed, mask)
            if len(hidden) != (0 if mask == "complete" else OUTAGE_LENGTH):
                raise AssertionError("omission count differs across conditions")
            retained = [case for case in cases if case.step not in hidden]
            observed = [None if case.step in hidden else case.action for case in holdout]
            forecasts = {}
            for policy in POLICIES:
                predictions = [forecast(retained, case, policy, DELAY) for case in holdout]
                if policy == "frozen":
                    if predictions != frozen:
                        raise AssertionError("a holdout mask affected the frozen policy")
                    frozen_controls += 1
                for case, prediction in zip(holdout, predictions, strict=True):
                    if any(step in hidden or step >= case.step or
                           (step >= 0 and step + DELAY + 1 > case.step)
                           for step in prediction["evidence_steps"]):
                        raise AssertionError("a forecast used unavailable evidence")
                    checked_forecasts += 1
                forecasts[policy] = [prediction["action"] for prediction in predictions]
            for phase, (start, end) in PHASES.items():
                eligible = end - start
                labels = observed[start:end]
                actions = {policy: values[start:end] for policy, values in forecasts.items()}
                correct = {
                    policy: sum(a == b for a, b in zip(values, truth[start:end], strict=True))
                    for policy, values in actions.items()
                }
                common = {
                    "regime": regime, "seed": seed, "mask": mask, "phase": phase,
                    "eligible": eligible, "observed": sum(label is not None for label in labels),
                    "input_sha256": input_digest, "hidden_sha256": digest(sorted(hidden)),
                }
                for policy, values in actions.items():
                    scores.append({
                        **common, "policy": policy, "correct": correct[policy],
                        "answered": sum(value is not None for value in values),
                    })
                for first, second in combinations(POLICIES, 2):
                    low, high, _, _ = paired_bounds(actions[first], actions[second], labels)
                    delta = correct[first] - correct[second]
                    if not low <= delta <= high or (mask == "complete" and low != high):
                        raise AssertionError("paired bounds exclude the oracle or fail the complete control")
                    pairs.append({
                        **common, "policy_a": first, "policy_b": second, "oracle_delta": delta,
                        "lower": low, "upper": high, "rank": rank(low, high),
                    })
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "scores": scores, "pairs": pairs,
        "checked_forecasts": checked_forecasts, "frozen_controls": frozen_controls,
    }


def summarize(rows, keys, measures, path):
    groups = {}
    for row in rows:
        key = tuple(row[field] for field in keys)
        groups.setdefault(key, []).append(row)
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow((*keys, "seeds", *measures))
        for key, group in sorted(groups.items()):
            means = [round(fmean(measure(row) for row in group), 9) for measure in measures.values()]
            writer.writerow((*key, len(group), *means))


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
    keys = ("regime", "mask", "phase")
    summarize(report["scores"], (*keys, "policy"), {
        "visible_share": lambda row: row["observed"] / row["eligible"],
        "oracle_correct_per_eligible": lambda row: row["correct"] / row["eligible"],
        "coverage": lambda row: row["answered"] / row["eligible"],
    }, args.output / "scores.csv")
    summarize(report["pairs"], (*keys, "policy_a", "policy_b"), {
        "strict_rank_share": lambda row: row["rank"] in ("a", "b"),
        "tie_share": lambda row: row["rank"] == "tie",
        "mean_bound_width": lambda row: (row["upper"] - row["lower"]) / row["eligible"],
    }, args.output / "rankings.csv")


if __name__ == "__main__":
    main()
