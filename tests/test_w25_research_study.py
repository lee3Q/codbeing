from copy import deepcopy
import json
from pathlib import Path

import pytest

from codbeing.research_study import analyze


FIXTURE = Path(__file__).resolve().parents[1] / "research/w25/fixtures/study-replay.json"


def manifest():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_issued_coverage_and_eligible_denominator_include_missing_cases():
    report = analyze(manifest(), FIXTURE.parent)
    assert report["eligible"] == 3
    assert report["issued"] == report["outcomes"]["compared"] == 1
    assert report["coverage"] == 1 / 3
    assert report["paired_complete_case_accuracy"] == {"existing": 1.0, "majority": 0.0}
    assert report["verified_correct_per_eligible"] == {"existing": 1 / 3, "majority": 0.0}


def test_cutoff_leaves_late_outcomes_in_the_denominator():
    data = manifest()
    data["recorded_by"] = "2026-09-24T06:52:20+00:00"
    report = analyze(data, FIXTURE.parent)
    assert report["outcomes"]["recorded_after_cutoff"] == 1
    assert report["outcomes"]["compared"] == 0
    assert report["paired_complete_case_accuracy"] == {"existing": None, "majority": None}


def test_wrong_anchor_and_duplicate_journal_fail_without_partial_aggregation():
    data = manifest()
    data["cases"][0]["issued_head"] = "0" * 64
    with pytest.raises(ValueError, match="external anchor"):
        analyze(data, FIXTURE.parent)

    data = manifest()
    data["cases"].append(deepcopy(data["cases"][0]))
    with pytest.raises(ValueError, match="journal directories must be unique"):
        analyze(data, FIXTURE.parent)
