"""Compare policy rankings when both forecasts share the same unseen outcomes."""

from __future__ import annotations

import argparse
import csv
from itertools import combinations, product
import json
from pathlib import Path
from statistics import fmean

from codbeing.research_backtest import CHOICES, SEEDS
from .prospective_bounds import evaluate
from .prospective_missingness import DELAY, HIDDEN_COUNTS, MECHANISMS, withheld_steps
from .prospective_sensitivity import digest
from .prospective_sequential import PHASES, POLICIES, REGIMES, TRAIN_SIZE, forecast, generate

KEYS = ("regime", "hidden_per_block", "mechanism", "policy_a", "policy_b", "phase")


def correct_delta(first, second, actual):
    return int(first == actual) - int(second == actual)


def paired_bounds(first, second, observed):
    lower = upper = visible_delta = visible = 0
    for a, b, actual in zip(first, second, observed, strict=True):
        if actual is None:
            possibilities = [correct_delta(a, b, action) for action in CHOICES]
            lower += min(possibilities)
            upper += max(possibilities)
        else:
            difference = correct_delta(a, b, actual)
            lower += difference
            upper += difference
            visible_delta += difference
            visible += 1
    if not observed:
        raise ValueError("cannot compare an empty roster")
    return lower, upper, visible_delta, visible


def rank(lower, upper):
    if lower > 0:
        return "a"
    if upper < 0:
        return "b"
    if lower == upper == 0:
        return "tie"
    return "undetermined"


def score_count(eligible, rate):
    return round(rate * eligible)


def run(seeds, reference=None):
    trials = []
    negative_controls = wide_negative_controls = prior_matches = 0
    settings = [(0, "complete"), *product(HIDDEN_COUNTS[1:], MECHANISMS)]
    for regime, seed in product(REGIMES, seeds):
        cases = generate(regime, seed)
        holdout = cases[TRAIN_SIZE:]
        input_hash = digest([(case.step, case.tag, case.action) for case in cases])
        actual = [case.action for case in holdout]
        for count, mechanism in settings:
            hidden = withheld_steps(cases, seed, count, mechanism) if count else set()
            available = [case for case in cases if case.step not in hidden]
            observed = [None if case.step in hidden else case.action for case in holdout]
            predictions = {
                policy: [forecast(available, query, policy, DELAY) for query in holdout]
                for policy in POLICIES
            }
            for phase, (start, end) in PHASES.items():
                outcomes = observed[start:end]
                actual_phase = actual[start:end]
                eligible = len(outcomes)
                actions = {}
                marginals = {}
                full_scores = {}
                for policy, forecasts in predictions.items():
                    rows = forecasts[start:end]
                    choices = [row["action"] for row in rows]
                    actions[policy] = choices
                    result = evaluate(choices, outcomes)
                    marginals[policy] = (
                        score_count(eligible, result["lower_bound"]),
                        score_count(eligible, result["upper_bound"]),
                    )
                    full_scores[policy] = sum(a == b for a, b in zip(choices, actual_phase, strict=True))
                    if reference is not None:
                        key = (regime, seed, count, mechanism, policy, phase)
                        prior = reference[key]
                        if (
                            prior["input_sha256"] != input_hash
                            or prior["forecasts_sha256"] != digest(rows)
                            or prior["lower_bound"] != result["lower_bound"]
                            or prior["upper_bound"] != result["upper_bound"]
                            or prior["oracle_correct_per_eligible"] != full_scores[policy] / eligible
                        ):
                            raise AssertionError(f"previous round differs for {key}")
                        prior_matches += 1
                control = actions["rolling"]
                low, high, _, _ = paired_bounds(control, control, outcomes)
                if (low, high) != (0, 0):
                    raise AssertionError("identical predictions must tie")
                negative_controls += 1
                control_low, control_high = marginals["rolling"]
                wide_negative_controls += control_low < control_high
                for first, second in combinations(POLICIES, 2):
                    low, high, observed_delta, visible = paired_bounds(
                        actions[first], actions[second], outcomes,
                    )
                    a_low, a_high = marginals[first]
                    b_low, b_high = marginals[second]
                    separate_low, separate_high = a_low - b_high, a_high - b_low
                    truth = full_scores[first] - full_scores[second]
                    if not separate_low <= low <= truth <= high <= separate_high:
                        raise AssertionError("paired bounds must nest and cover the complete score")
                    if count == 0 and (separate_low != truth or separate_high != truth):
                        raise AssertionError("complete-label control must give the exact difference")
                    trials.append({
                        "regime": regime, "seed": seed, "hidden_per_block": count,
                        "mechanism": mechanism, "policy_a": first, "policy_b": second,
                        "phase": phase, "eligible": eligible, "visible": visible,
                        "visible_delta": observed_delta, "oracle_delta": truth,
                        "paired_lower": low, "paired_upper": high,
                        "separate_lower": separate_low, "separate_upper": separate_high,
                        "paired_rank": rank(low, high),
                        "separate_rank": rank(separate_low, separate_high),
                        "oracle_rank": rank(truth, truth),
                    })
    return {
        "data_origin": "synthetic", "seeds": list(seeds), "trials": trials,
        "identical_controls": negative_controls,
        "identical_controls_with_wide_separate_bounds": wide_negative_controls,
        "prior_matches": prior_matches,
    }


def summarize(trials):
    groups = {}
    for row in trials:
        key = tuple(row[field] for field in KEYS)
        groups.setdefault(key, []).append(row)
    for key, rows in sorted(groups.items()):
        strict = ("a", "b")
        yield (
            *key, len(rows),
            sum(row["separate_rank"] in strict for row in rows),
            sum(row["paired_rank"] in strict for row in rows),
            sum(row["separate_rank"] == "tie" for row in rows),
            sum(row["paired_rank"] == "tie" for row in rows),
            sum(row["oracle_rank"] == "tie" for row in rows),
            sum(rank(row["visible_delta"], row["visible_delta"]) in strict and
                rank(row["visible_delta"], row["visible_delta"]) != row["oracle_rank"]
                for row in rows),
            round(fmean((row["separate_upper"] - row["separate_lower"]) / row["eligible"]
                        for row in rows), 9),
            round(fmean((row["paired_upper"] - row["paired_lower"]) / row["eligible"]
                        for row in rows), 9),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new result directory")
    parser.add_argument("--reference", type=Path, help="previous prospective_bounds trials.json")
    parser.add_argument("--seed", type=int, action="append", dest="seeds")
    args = parser.parse_args()
    seeds = args.seeds or SEEDS
    if len(seeds) != len(set(seeds)):
        parser.error("seeds must be unique")
    reference = None
    if args.reference is not None:
        fields = ("regime", "seed", "hidden_per_block", "mechanism", "policy", "phase")
        with args.reference.open(encoding="utf-8") as source:
            rows = json.load(source)["trials"]
        reference = {tuple(row[field] for field in fields): row for row in rows}
        if len(reference) != len(rows):
            parser.error("reference contains duplicate trial keys")
    report = run(seeds, reference)
    args.output.mkdir(parents=True, mode=0o700)
    with (args.output / "trials.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, separators=(",", ":"), allow_nan=False)
        file.write("\n")
    with (args.output / "summary.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow((
            *KEYS, "seeds", "separate_strict", "paired_strict", "separate_tied", "paired_tied",
            "oracle_tied", "incorrect_visible_strict", "mean_separate_width", "mean_paired_width",
        ))
        writer.writerows(summarize(report["trials"]))


if __name__ == "__main__":
    main()
