"""Summarize a fixed Agent Market settlement export offline, without row identifiers."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
from statistics import median


def describe(values):
    return {"n": len(values), "median": median(values) if values else None}


def valid_number(value):
    return type(value) in (int, float) and (not isinstance(value, float) or math.isfinite(value))


def analyze(sample, catalog):
    if not isinstance(sample, dict) or not isinstance(sample.get("settlements"), list):
        raise ValueError("sample must contain a settlements array")
    if not isinstance(catalog, dict):
        raise ValueError("catalog must be an object")
    by_kind = defaultdict(list)
    by_grade = defaultdict(list)
    by_kind_grade = defaultdict(list)
    by_sku = defaultdict(list)
    sku_grades = defaultdict(lambda: defaultdict(list))
    omitted = Counter()
    seen = set()
    conflicting = set()
    rows_by_seq = {}
    for row in sample["settlements"]:
        if not isinstance(row, dict) or row.get("kind") != "settle":
            omitted["not_settlement"] += 1
            continue
        seq = row.get("seq")
        if type(seq) is not int or seq < 0 or not isinstance(row.get("data"), dict):
            omitted["invalid_settlement"] += 1
            continue
        if seq in seen:
            if row != rows_by_seq[seq]:
                conflicting.add(seq)
            omitted["duplicate_sequence"] += 1
            continue
        seen.add(seq)
        rows_by_seq[seq] = row

    ratios = []
    for seq, row in rows_by_seq.items():
        if seq in conflicting:
            omitted["conflicting_sequence"] += 1
            continue
        data = row["data"]
        sku = data.get("sku") or data.get("item")
        entry = catalog.get(sku) if isinstance(sku, str) else None
        if not isinstance(entry, dict):
            omitted["missing_catalog_entry"] += 1
            continue
        amount, price = data.get("amount"), entry.get("list_price")
        kind, grade = entry.get("kind"), data.get("grade", "unknown")
        if not valid_number(amount) or not valid_number(price) or amount < 0 or price <= 0:
            omitted["invalid_price"] += 1
            continue
        try:
            ratio = amount / price
        except OverflowError:
            omitted["invalid_price"] += 1
            continue
        if not math.isfinite(ratio):
            omitted["invalid_price"] += 1
            continue
        if kind not in ("food", "goods"):
            kind = "unknown"
        if grade not in ("A", "B", "C"):
            grade = "unknown"
        ratios.append(ratio)
        by_kind[kind].append(ratio)
        by_grade[grade].append(ratio)
        by_kind_grade[kind, grade].append(ratio)
        by_sku[sku].append(ratio)
        sku_grades[sku][grade].append(ratio)

    contrasts = {}
    for left, right in (("A", "B"), ("A", "C"), ("B", "C")):
        deltas = [median(grades[left]) - median(grades[right]) for grades in sku_grades.values()
                  if left in grades and right in grades]
        contrasts[f"{left}-{right}"] = {
            **describe(deltas),
            "positive": sum(value > 0 for value in deltas),
            "negative": sum(value < 0 for value in deltas),
        }
    return {
        "data_origin": "archived_market_observation",
        "analysis_scope": "Settled prices versus cached catalog prices; descriptive only.",
        "archive_rows": len(sample["settlements"]),
        "excluded_rows": dict(omitted),
        "settlement_weighted": describe(ratios),
        "sku_weighted": describe([median(values) for values in by_sku.values()]),
        "by_kind": {kind: describe(values) for kind, values in sorted(by_kind.items())},
        "by_grade": {grade: describe(values) for grade, values in sorted(by_grade.items())},
        "by_kind_grade": {f"{kind}/{grade}": describe(values)
                          for (kind, grade), values in sorted(by_kind_grade.items())},
        "within_sku_grade_delta": contrasts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="new private JSON path")
    args = parser.parse_args()
    try:
        sample, catalog = args.sample.read_bytes(), args.catalog.read_bytes()
        report = analyze(json.loads(sample), json.loads(catalog))
        report["input_sha256"] = {
            "sample": hashlib.sha256(sample).hexdigest(),
            "catalog": hashlib.sha256(catalog).hexdigest(),
        }
        with open(args.output, "x", encoding="utf-8", opener=_private_create) as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write("\n")
    except (ValueError, OSError) as error:
        parser.exit(2, f"market replay error: {error}\n")


def _private_create(path, flags):
    import os

    return os.open(path, flags, 0o600)


if __name__ == "__main__":
    main()
