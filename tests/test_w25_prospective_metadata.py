from research.w25.prospective_metadata import forecasts


def evidence(key, action):
    return {
        "id": key, "situation": "Fictional choice", "source_type": "direct_decision",
        "conditions": ["known"], "action": action, "reason": "Fictional evidence",
        "pressure": "Fixed", "alternatives": ["other"],
    }


def holdout(tag):
    return [
        ({"id": "test", "situation": "Fictional evaluation", "conditions": [tag]},
         "2026-01-02T12:00:00+00:00",
         {"scenario_id": "test", "recorded_at": "2026-01-02T13:00:00+00:00", "action": "a",
          "reason": "Fixed outcome"})
    ]


def test_renaming_tied_evidence_can_flip_the_action_but_reordering_rows_cannot():
    records = [evidence("one", "a"), evidence("two", "b")]
    original = forecasts(records, holdout("known"), 0, "original", "original")
    reordered = forecasts(records, holdout("known"), 0, "original", "original", reverse_rows=True)
    renamed = forecasts(records, holdout("known"), 0, "original", "reverse")
    assert original == reordered
    assert original[0]["action"] == "a"
    assert renamed[0]["action"] == "b"
    assert renamed[0]["evidence"] == "two"


def test_only_shared_tags_remove_abstention_or_raise_confidence():
    records = [evidence("one", "a"), evidence("two", "b")]
    assert forecasts(records, holdout("unseen"), 0, "query_only", "original")[0]["action"] is None
    assert forecasts(records, holdout("unseen"), 0, "universal", "original")[0]["confidence"] == "low"
    assert forecasts(records, holdout("known"), 0, "universal", "original")[0]["confidence"] == "moderate"
