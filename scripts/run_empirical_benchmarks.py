#!/usr/bin/env python3
"""Run and validate the deterministic Human30 empirical scenarios."""

from __future__ import annotations

import argparse
import json

from codbeing.benchmarks import (
    DEFAULT_BENCHMARK_SEED,
    run_empirical_benchmarks,
    validate_empirical_benchmarks,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_BENCHMARK_SEED)
    parser.add_argument("--check-replay", action="store_true")
    args = parser.parse_args()

    report = run_empirical_benchmarks(args.seed)
    validate_empirical_benchmarks(report)
    if args.check_replay and report != run_empirical_benchmarks(args.seed):
        raise SystemExit("deterministic replay mismatch")
    print(json.dumps(report, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
