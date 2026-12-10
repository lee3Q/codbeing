"""Compare permanent loss with a recovery-time batch on a fixed event roster."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from itertools import product
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import SEEDS
from .prospective_missingness import DELAY
from .prospective_outages import CHANGE_STEP, OUTAGE_LENGTH, STARTS
from .prospective_rankings import paired_bounds, rank
from .prospective_sensitivity import digest
from .prospective_sequential import HORIZON, POLICIES, REGIMES, TRAIN_SIZE, Case, forecast, generate

MODES = ("complete", "permanent", "batch")


@dataclass(frozen=True)
class BackfilledCase(Case):
    recovery_step: int

    def released_at(self, delay):
        return max(super().released_at(delay), self.recovery_step)


def retained_cases(cases, start, end, mode):
    recovery = end + DELAY
    retained = []
    for case in cases:
        if mode == "complete" or not start <= case.step < end:
            retained.append(case)
        elif mode == "batch":
            retained.append(BackfilledCase(case.step, case.tag, case.action, recovery))
    return retained


def run(seeds):
    scores, ranks = [], []
    checked_forecasts = checked_prefixes = frozen_controls = 0
    for regime, seed in product(REGIMES, seeds):
        cases = generate(regime, seed, change_step=CHANGE_STEP)
        holdout = cases[TRAIN_SIZE:]
        input_hash = digest([(case.step, case.tag, case.action) for case in cases])
        for window, start in STARTS.items():
            end = start + OUTAGE_LENGTH
            recovery = end + DELAY
            phases = {"all": (0, HORIZON), "outage": (start, end),
                      "next_24_from_release": (recovery, recovery + 24)}
            predictions_by_mode = {}
            for mode in MODES:
                retained = retained_cases(cases, start, end, mode)
                released = {case.step: case.released_at(DELAY) for case in retained}
                predictions = {}
                for policy in POLICIES:
                    rows = [forecast(retained, query, policy, DELAY) for query in holdout]
                    for query, row in zip(holdout, rows, strict=True):
                        if any(step >= query.step or released[step] > query.step
                               for step in row["evidence_steps"]):
                            raise AssertionError("forecast accessed evidence before release")
                        checked_forecasts += 1
                    predictions[policy] = rows
                    if policy == "frozen" and mode != "complete":
                        if rows != predictions_by_mode["complete"][policy]:
                            raise AssertionError("outage changed frozen predictions")
                        frozen_controls += 1
                    if mode == "batch":
                        if rows[:recovery] != predictions_by_mode["permanent"][policy][:recovery]:
                            raise AssertionError("batch changed a prediction made before release")
                        checked_prefixes += recovery
                    for phase, (lo, hi) in phases.items():
                        segment = rows[lo:hi]
                        actual = holdout[lo:hi]
                        num_correct = sum(row["action"] == case.action
                                          for row, case in zip(segment, actual, strict=True))
                        scores.append({
                            "regime": regime, "seed": seed, "window": window, "mode": mode,
                            "policy": policy, "phase": phase, "eligible": len(actual),
                            "correct": num_correct,
                            "answered": sum(row["action"] is not None for row in segment),
                            "input_sha256": input_hash, "forecasts_sha256": digest(segment),
                        })
                predictions_by_mode[mode] = predictions
                first = [row["action"] for row in predictions["rolling"][start:end]]
                second = [row["action"] for row in predictions["expanding"][start:end]]
                true_labels = [case.action for case in holdout[start:end]]
                oracle = sum(int(a == actual) - int(b == actual)
                             for a, b, actual in zip(first, second, true_labels, strict=True))
                for cutoff in (recovery - 1, recovery, HORIZON + DELAY):
                    visible_labels = [case.action if case.step in released and released[case.step] <= cutoff
                                      else None for case in holdout[start:end]]
                    lo, hi, _, visible = paired_bounds(first, second, visible_labels)
                    if not lo <= oracle <= hi:
                        raise AssertionError("paired score range excludes the oracle")
                    ranks.append({
                        "regime": regime, "seed": seed, "window": window, "mode": mode,
                        "cutoff": cutoff, "visible": visible, "lower": lo, "upper": hi,
                        "oracle": oracle, "rank": rank(lo, hi),
                    })
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "scores": scores, "ranks": ranks,
        "checked_forecasts": checked_forecasts, "checked_unchanged_prefix_predictions": checked_prefixes,
        "frozen_controls": frozen_controls,
    }


def write_summary(rows, keys, metrics, path):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[field] for field in keys), []).append(row)
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow((*keys, "seeds", *metrics))
        for key, group in sorted(groups.items()):
            writer.writerow((*key, len(group), *(
                round(fmean(metric(row) for row in group), 9) for metric in metrics.values()
            )))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new result directory")
    args = parser.parse_args()
    report = run(SEEDS)
    args.output.mkdir(parents=True, mode=0o700)
    with (args.output / "trials.json").open("x", encoding="utf-8") as output:
        json.dump(report, output, separators=(",", ":"), allow_nan=False)
        output.write("\n")
    keys = ("regime", "window", "mode")
    write_summary(report["scores"], (*keys, "policy", "phase"), {
        "oracle_correct_per_eligible": lambda row: row["correct"] / row["eligible"],
        "coverage": lambda row: row["answered"] / row["eligible"],
    }, args.output / "scores.csv")
    write_summary(report["ranks"], (*keys, "cutoff"), {
        "visible_share": lambda row: row["visible"] / OUTAGE_LENGTH,
        "strict_rank_share": lambda row: row["rank"] in ("a", "b"),
        "tie_share": lambda row: row["rank"] == "tie",
        "mean_bound_width": lambda row: (row["upper"] - row["lower"]) / OUTAGE_LENGTH,
    }, args.output / "rankings.csv")


if __name__ == "__main__":
    main()
