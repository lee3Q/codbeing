"""Compare historical vote windows with delayed synthetic outcomes."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import fmean

from codbeing.research_backtest import CHOICES, SEEDS
from .prospective_gates import SEMANTIC_TAGS, top_action_votes
from .prospective_metadata import NOISE_RATE, TRAIN_SIZE
from .prospective_sensitivity import digest, score
from .prospective_votes import choose

REGIMES = ("persistent", "abrupt_reversal", "gradual_reversal")
DELAYS = (0, 4, 16)
POLICIES = ("frozen", "rolling", "expanding")
HORIZON = 96
RAMP = 24
THRESHOLD = Fraction(2, 3)
MIN_SUPPORT = 1
PHASES = {"all": (0, HORIZON), "early": (0, 16), "middle": (16, 48), "late": (48, HORIZON)}


@dataclass(frozen=True)
class Case:
    step: int
    tag: str
    action: str

    def released_at(self, delay):
        return 0 if self.step < 0 else self.step + delay + 1


def generate(regime, seed, *, change_step=0):
    """Generate the same underlying draws with a configurable holdout change point."""
    if not 0 <= change_step < HORIZON:
        raise ValueError("change point must be inside the holdout")
    rng = Random(seed)
    cases = []
    for step in range(-TRAIN_SIZE, HORIZON):
        favored = rng.random() < 0.5
        noisy = rng.random() < NOISE_RATE
        shift = rng.random()
        rate = 0.0
        if step >= change_step and regime == "abrupt_reversal":
            rate = 1.0
        elif step >= change_step and regime == "gradual_reversal":
            rate = min(1.0, (step - change_step + 1) / RAMP)
        takes_offer = favored ^ noisy ^ (shift < rate)
        cases.append(Case(step, "favorable" if favored else "unfavorable",
                          CHOICES[0 if takes_offer else 1]))
    return cases


def forecast(cases, query, policy, delay):
    available = [case for case in cases if case.step < query.step and case.released_at(delay) <= query.step]
    if policy == "frozen":
        available = [case for case in available if case.step < 0]
    elif policy == "rolling":
        available = available[-TRAIN_SIZE:]
    votes = top_action_votes(
        ({"conditions": [case.tag], "action": case.action} for case in available),
        [query.tag], SEMANTIC_TAGS,
    )
    action, status = choose(votes, THRESHOLD, MIN_SUPPORT)
    return {"action": action, "status": status, "evidence_steps": [case.step for case in available]}


def run(seeds):
    trials = []
    negative_checks = 0
    prediction_checks = 0
    for regime, seed in product(REGIMES, seeds):
        cases = generate(regime, seed)
        holdout = cases[TRAIN_SIZE:]
        data_sha = digest([(case.step, case.tag, case.action) for case in cases])
        frozen_reference = None
        for delay, policy in product(DELAYS, POLICIES):
            forecasts = []
            for query in holdout:
                result = forecast(cases, query, policy, delay)
                if any(step >= query.step or (step >= 0 and step + delay + 1 > query.step)
                       for step in result["evidence_steps"]):
                    raise AssertionError("a forecast accessed an outcome before release")
                forecasts.append(result)
                prediction_checks += 1
            if policy == "frozen":
                if frozen_reference is None:
                    frozen_reference = forecasts
                elif frozen_reference != forecasts:
                    raise AssertionError("label delay affected the frozen control")
                if delay:
                    negative_checks += 1
            for phase, (lo, hi) in PHASES.items():
                forecast_rows = forecasts[lo:hi]
                scores = score([
                    {"match": None if row["action"] is None else row["action"] == case.action}
                    for row, case in zip(forecast_rows, holdout[lo:hi], strict=True)
                ], "match")
                trials.append({
                    "regime": regime, "seed": seed, "delay": delay, "policy": policy,
                    "phase": phase, "input_sha256": data_sha, **scores,
                    "mean_training_size": fmean(len(row["evidence_steps"]) for row in forecast_rows),
                    "forecasts_sha256": digest(forecast_rows),
                })
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "noise_rate": NOISE_RATE,
        "warmup": TRAIN_SIZE, "horizon": HORIZON, "gradual_ramp": RAMP,
        "phases": PHASES, "delays": DELAYS, "threshold": str(THRESHOLD),
        "min_support": MIN_SUPPORT, "prediction_checks": prediction_checks,
        "frozen_delay_controls": negative_checks, "trials": trials,
    }


KEYS = ("regime", "delay", "policy", "phase")
METRICS = ("coverage", "correct_per_eligible", "accuracy_on_answered", "mean_training_size")


def summarize(trials):
    groups = {}
    for trial in trials:
        key = tuple(trial[field] for field in KEYS)
        groups.setdefault(key, []).append(trial)
    for key, rows in sorted(groups.items()):
        values = []
        for metric in METRICS:
            observed = [row[metric] for row in rows if row[metric] is not None]
            values.append(round(fmean(observed), 9) if observed else None)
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
        writer.writerow((*KEYS, "seeds", *METRICS))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
