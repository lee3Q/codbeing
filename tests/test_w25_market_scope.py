from research.w25.market_scope import analyze, order_hash


def test_archival_scope_uses_assignments_and_retains_conflicting_outcome_as_unresolved():
    def assign(order, group, timestamp):
        return {"event": "buyer_assigned", "order": order_hash(order), "ts": timestamp,
                "fallback_arm": group}

    trace = [
        assign("paid", "control", 10), assign("paid", "control", 11),
        assign("declined", "control", 15), assign("pending", "control", 19),
        assign("outside", "control", 20), assign("conflict", "control", 17),
        assign("conflict", "fallback", 17), assign("mixed", "fallback", 12),
        {"event": "buyer_abort", "order": order_hash("pending")},
    ]
    payments = [{"order": order, "paid": True} for order in ("paid", "mixed")]
    report = analyze({"settlements": [{"kind": "settle"}]}, trace, payments,
                     {"declined": "declined_before_complete", "mixed": "declined_before_complete"},
                     "fallback", (10, 20))
    assert report["settlement_export"] == {"rows": 1, "assignment_rows": 0}
    assert report["distinct_conflicting_assignments_excluded"] == 1
    assert report["ignored_assignment_events"] == {
        "duplicate_assignment_event": 1, "outside_enrollment_window": 1,
    }
    control = report["groups"]["control"]
    assert control["trace_and_payments"]["upper_recorded_payment_fraction"] == 1
    assert control["with_terminal_state"]["assigned_orders"] == 3
    assert control["with_terminal_state"]["lower_recorded_payment_fraction"] == 1 / 3
    assert control["with_terminal_state"]["upper_recorded_payment_fraction"] == 2 / 3
    fallback = report["groups"]["fallback"]["with_terminal_state"]
    assert fallback["conflicting_terminal_evidence"] == fallback["unresolved_orders"] == 1
    assert fallback["confirmed_payment_records"] == 0


def test_empty_or_missing_state_stays_distinct_and_empty_denominator_has_no_fraction():
    sample = {"settlements": []}
    empty = analyze(sample, [], [], {}, "price")
    absent = analyze(sample, [], [], None, "price")
    assert empty["groups"]["A"]["with_terminal_state"]["upper_recorded_payment_fraction"] is None
    assert absent["groups"]["A"]["with_terminal_state"] is None
