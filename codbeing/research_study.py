"""Aggregate an explicitly enumerated cohort of local prospective journals."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re

from .prospective import ProspectiveJournal
from .research_cycle import _timestamp


def analyze(manifest, directory: Path) -> dict:
    if not isinstance(manifest, dict) or manifest.get("data_origin") not in (
        "synthetic", "consented_local_observations",
    ):
        raise ValueError("manifest must identify a supported data_origin")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("manifest must enumerate eligible cases")
    cutoff = _timestamp(manifest.get("recorded_by"), "recorded_by")
    outcomes = Counter()
    correct = Counter()
    seen_journals = set()
    seen_predictions = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("each case must be an object")
        status = case.get("status")
        if status in ("withheld", "not_recorded"):
            if set(case) != {"status"}:
                raise ValueError(f"{status} cases must contain only their status")
            outcomes[status] += 1
            continue
        if status != "issued" or set(case) != {"status", "journal", "issued_head"}:
            raise ValueError("issued cases require journal and issued_head")
        journal_name, issued_head = case["journal"], case["issued_head"]
        if not isinstance(journal_name, str) or not journal_name or Path(journal_name).is_absolute():
            raise ValueError("journal must be a path relative to the manifest")
        if not isinstance(issued_head, str) or not re.fullmatch(r"[a-f0-9]{64}", issued_head):
            raise ValueError("issued_head must be a SHA-256 hash")
        journal = ProspectiveJournal(directory / journal_name)
        if journal.directory in seen_journals:
            raise ValueError("journal directories must be unique")
        seen_journals.add(journal.directory)
        receipt, model, comparison = journal._verified_snapshot(expected_issued_head=issued_head)
        if receipt["prediction_id"] in seen_predictions:
            raise ValueError("predictions must be unique")
        seen_predictions.add(receipt["prediction_id"])
        if comparison is None:
            outcomes["awaiting_actual"] += 1
            continue
        if _timestamp(comparison["actual_recorded_at"], "actual_recorded_at") > cutoff:
            outcomes["recorded_after_cutoff"] += 1
            continue
        outcomes["compared"] += 1
        counts = Counter(item["action"] for item in model["evidence"])
        majority = min(counts, key=lambda action: (-counts[action], action))
        correct["existing"] += comparison["action_match"]
        correct["majority"] += majority == comparison["actual_action"]

    resolved = outcomes["compared"]
    eligible = len(cases)
    issued = len(seen_predictions)
    return {
        "data_origin": manifest["data_origin"],
        "recorded_by": cutoff.isoformat(),
        "eligible": eligible,
        "issued": issued,
        "outcomes": {status: outcomes[status] for status in (
            "withheld", "not_recorded", "awaiting_actual", "recorded_after_cutoff", "compared",
        )},
        "coverage": issued / eligible,
        "paired_complete_case_accuracy": {
            policy: correct[policy] / resolved if resolved else None
            for policy in ("existing", "majority")
        },
        "verified_correct_per_eligible": {
            policy: correct[policy] / eligible for policy in ("existing", "majority")
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--expected-manifest-sha256", metavar="HEX",
                        help="SHA-256 of the original manifest bytes, saved separately")
    parser.add_argument("--output", type=Path, required=True, help="new private JSON path")
    args = parser.parse_args()
    expected = args.expected_manifest_sha256
    if expected is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        parser.error("--expected-manifest-sha256 must be 64 hexadecimal characters")
    try:
        data = args.manifest.read_bytes()
        actual_digest = hashlib.sha256(data).hexdigest()
        if expected is not None and actual_digest != expected.lower():
            parser.exit(2, "study manifest SHA-256 differs from the expected digest\n")
        report = analyze(json.loads(data), args.manifest.resolve().parent)
        report["manifest_sha256"] = actual_digest
        with open(
            args.output, "x", encoding="utf-8",
            opener=lambda path, flags: os.open(path, flags, 0o600),
        ) as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write("\n")
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(2, "study evidence failed validation; check the manifest and local journals\n")


if __name__ == "__main__":
    main()
