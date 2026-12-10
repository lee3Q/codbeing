"""Stress-test synthetic vote forecasts with action-dependent missing outcomes."""

from __future__ import annotations

import argparse
import csv
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import fmean

from codbeing.research_backtest import CHOICES, SEEDS
from .prospective_sensitivity import digest, score
from .prospective_sequential import HORIZON, PHASES, POLICIES, REGIMES, TRAIN_SIZE, forecast, generate

BLOCK_SIZE = 8
HIDDEN_COUNTS = (0, 2, 4)
MECHANISMS = ("random", "hide_take_first", "hide_skip_first")
DELAY = 4


def withheld_steps(cases, seed, hidden_per_block, mechanism):
    holdout = [case for case in cases if case.step >= 0]
    if len(holdout) % BLOCK_SIZE:
        raise ValueError("holdout must contain complete blocks")
    if not 0 <= hidden_per_block <= BLOCK_SIZE:
        raise ValueError("withheld count is outside the block size")
    preferred = {"random": None, "hide_take_first": CHOICES[0],
                 "hide_skip_first": CHOICES[1]}[mechanism]
    rng = Random(f"w25-missingness:{seed}")
    hidden = set()
    for i in range(0, len(holdout), BLOCK_SIZE):
        order = holdout[i:i + BLOCK_SIZE]
        rng.shuffle(order)
        if preferred is not None:
            order.sort(key=lambda case: case.action != preferred)
        hidden.update(case.step for case in order[:hidden_per_block])
    return hidden


def run(seeds):
    trials = []
    checked_predictions = 0
    checked_controls = 0
    for regime, seed in product(REGIMES, seeds):
        cases = generate(regime, seed)
        holdout = cases[TRAIN_SIZE:]
        fixed = digest([(c.step, c.tag, c.action) for c in cases])
        frozen = [forecast(cases, q, "frozen", DELAY) for q in holdout]
        settings = [(0, "complete"), *product(HIDDEN_COUNTS[1:], MECHANISMS)]
        for count, mechanism in settings:
            hidden = withheld_steps(cases, seed, count, mechanism) if count else set()
            if len(hidden) != HORIZON // BLOCK_SIZE * count:
                raise AssertionError("withheld-count control failed")
            if any(sum(step in hidden for step in range(i, i + BLOCK_SIZE)) != count
                   for i in range(0, HORIZON, BLOCK_SIZE)):
                raise AssertionError("block allocation changed")
            visible = [case for case in cases if case.step not in hidden]
            for policy in POLICIES:
                predictions = [forecast(visible, query, policy, DELAY) for query in holdout]
                for query, prediction in zip(holdout, predictions, strict=True):
                    if any(step in hidden or step >= query.step or
                           (step >= 0 and step + DELAY + 1 > query.step)
                           for step in prediction["evidence_steps"]):
                        raise AssertionError("forecast used hidden or not-yet-released evidence")
                    checked_predictions += 1
                if policy == "frozen":
                    if predictions != frozen:
                        raise AssertionError("missingness affected the frozen model")
                    checked_controls += 1
                for phase, (start, end) in PHASES.items():
                    results = predictions[start:end]
                    evaluated = holdout[start:end]
                    shown_outcomes = [case for case in evaluated if case.step not in hidden]
                    scores = score([
                        {"match": None if row["action"] is None else row["action"] == case.action}
                        for row, case in zip(results, evaluated, strict=True)
                    ], "match")
                    trials.append({
                        "regime": regime, "seed": seed, "hidden_per_block": count,
                        "mechanism": mechanism, "policy": policy, "phase": phase,
                        "input_sha256": fixed, "forecasts_sha256": digest(results), **scores,
                        "visible_take_share": fmean(c.action == CHOICES[0] for c in shown_outcomes),
                        "prediction_take_share": fmean(row["action"] == CHOICES[0] for row in results),
                    })
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "block_size": BLOCK_SIZE,
        "delay": DELAY, "hidden_per_block": HIDDEN_COUNTS, "trials": trials,
        "checked_predictions": checked_predictions, "checked_controls": checked_controls,
    }


KEYS = ("regime", "hidden_per_block", "mechanism", "policy", "phase")
METRICS = ("coverage", "correct_per_eligible", "accuracy_on_answered",
           "visible_take_share", "prediction_take_share")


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
        writer.writerow((*KEYS, "seeds", *METRICS))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
