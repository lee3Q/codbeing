"""Audit denominators and recorded payment bounds in an offline market archive."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3

from .market_replay import _private_create

ARMS = {
    "price": ("arm", ("A", "B")),
    "shop": ("shop_arm", ("control", "history")),
    "fallback": ("fallback_arm", ("control", "fallback")),
}
ORDER_HASH = re.compile(r"[0-9a-f]{16}")


def order_hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def assignments(events, experiment, window):
    field, arms = ARMS[experiment]
    enrolled = {}
    skipped = Counter()
    for event in events:
        if event.get("event") != "buyer_assigned":
            continue
        oid, group, ts = event.get("order"), event.get(field), event.get("ts")
        if group not in arms:
            skipped["missing_or_unsupported_arm"] += 1
            continue
        if not isinstance(oid, str) or not ORDER_HASH.fullmatch(oid):
            skipped["missing_or_invalid_order_hash"] += 1
            continue
        if window is not None:
            if type(ts) not in (int, float) or (isinstance(ts, float) and not math.isfinite(ts)):
                skipped["invalid_enrollment_time"] += 1
                continue
            if not window[0] <= ts < window[1]:
                skipped["outside_enrollment_window"] += 1
                continue
        groups = enrolled.setdefault(oid, set())
        if group in groups:
            skipped["duplicate_assignment_event"] += 1
        groups.add(group)
    return enrolled, skipped


def outcome_span(assigned, paid, declined=()):
    paid = assigned.intersection(paid)
    declined = assigned.intersection(declined)
    conflicts = paid & declined
    paid -= conflicts
    declined -= conflicts
    unresolved = len(assigned) - len(paid) - len(declined)
    total = len(assigned)
    return {
        "assigned_orders": total, "confirmed_payment_records": len(paid),
        "confirmed_declined_state": len(declined), "unresolved_orders": unresolved,
        "conflicting_terminal_evidence": len(conflicts),
        "lower_recorded_payment_fraction": len(paid) / total if total else None,
        "upper_recorded_payment_fraction": (len(paid) + unresolved) / total if total else None,
    }


def analyze(settlements, events, payments, states, experiment, window=None):
    if not isinstance(settlements, dict) or not isinstance(settlements.get("settlements"), list):
        raise ValueError("settlements must contain a settlements array")
    if window is not None and not window[0] < window[1]:
        raise ValueError("window start must precede window end")
    enrolled, skipped = assignments(events, experiment, window)
    fields = ARMS[experiment][1]
    payment_rows = [row["order"] for row in payments
                    if row.get("paid") is True and isinstance(row.get("order"), str) and row["order"]]
    states_available = states is not None
    states = states if states_available else {}
    raw_orders = set(payment_rows) | states.keys()
    hashes = {order: order_hash(order) for order in raw_orders}
    if len(set(hashes.values())) != len(hashes):
        raise ValueError("distinct raw order IDs have the same trace hash")
    paid = {hashes[order] for order in payment_rows}
    declined = {hashes[order] for order, state in states.items() if state == "declined_before_complete"}
    eligible = {oid for oid, groups in enrolled.items() if len(groups) == 1}
    results = {}
    for field in fields:
        assigned = {oid for oid in eligible if enrolled[oid] == {field}}
        results[field] = {
            "trace_and_payments": outcome_span(assigned, paid),
            "with_terminal_state": outcome_span(assigned, paid, declined) if states_available else None,
        }
    return {
        "experiment": experiment, "enrollment_window": window,
        "settlement_export": {
            "rows": len(settlements["settlements"]),
            "assignment_rows": sum(isinstance(row, dict) and row.get("kind") == "buyer_assigned"
                                   for row in settlements["settlements"]),
        },
        "trace_event_counts": dict(sorted(Counter(str(row.get("event")) for row in events).items())),
        "payment_rows_without_timestamp": sum("ts" not in row for row in payments),
        "paid_records_without_eligible_assignment": len(paid - eligible),
        "distinct_conflicting_assignments_excluded": len(enrolled) - len(eligible),
        "ignored_assignment_events": dict(sorted(skipped.items())),
        "groups": results,
    }


def load_jsonl(path):
    rows = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                raise ValueError(f"invalid JSONL row at line {number}") from None
            if not isinstance(row, dict):
                raise ValueError(f"expected object at JSONL line {number}")
            rows.append(row)
    return rows


def load_states(path):
    # This input is a frozen SQLite backup. Immutable read mode avoids journals.
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return dict(db.execute("SELECT order_id, state FROM buyer"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("settlements", "trace", "payments"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--states", type=Path)
    parser.add_argument("--experiment", choices=tuple(ARMS), required=True)
    parser.add_argument("--window", nargs=2, type=int, metavar=("START", "END"))
    parser.add_argument("--output", type=Path, required=True, help="new private JSON file")
    args = parser.parse_args()
    try:
        report = analyze(
            json.loads(args.settlements.read_bytes()), load_jsonl(args.trace), load_jsonl(args.payments),
            load_states(args.states) if args.states else None, args.experiment, args.window,
        )
        with open(args.output, "x", encoding="utf-8", opener=_private_create) as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write("\n")
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f"market scope audit failed: {error}\n")


if __name__ == "__main__":
    main()
