"""Replay the public synthetic study and verify journal rejection cases."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

FIXTURE = Path("research/w25/fixtures/study-replay.json")
JOURNAL = Path("examples/synthetic-prospective")
SUMMARY = Path("research/w25/results/study-replay-summary.json")
FINAL_HEAD = "33de20a4195d436d62e2473f5242111612eb7db83c2ef57946007b49c6197e4f"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def invoke(checkout, module, *args):
    return subprocess.run(
        [sys.executable, "-B", "-E", "-s", "-m", module, *map(str, args)],
        cwd=checkout, capture_output=True, text=True, timeout=30,
    )


def run(checkout):
    expected = (checkout / SUMMARY).read_bytes()
    manifest = json.loads((checkout / FIXTURE).read_bytes())
    journal = checkout / JOURNAL
    actual_recorded_at = json.loads((journal / "actual.json").read_bytes())["recorded_at"]
    events = (journal / "events.jsonl").read_text(encoding="utf-8").splitlines()
    rows = []
    with TemporaryDirectory(prefix="w25-study-replay-") as temp:
        scratch = Path(temp)
        baseline = scratch / "baseline.json"
        result = invoke(checkout, "codbeing.research_study", FIXTURE, "--output", baseline)
        if result.returncode != 0 or baseline.read_bytes() != expected:
            raise AssertionError("clean study did not match the committed summary")
        verified = invoke(checkout, "codbeing.prospective", "verify", JOURNAL, "--expected-head", FINAL_HEAD)
        if verified.returncode != 0 or json.loads(verified.stdout)["status"] != "compared":
            raise AssertionError("complete journal did not match its final head")
        rows.append({"case": "clean_reference", "exit_code": result.returncode,
                     "byte_equal_to_committed": True, "final_head_verified": True})

        altered_files = {
            "changed_model": "model.json",
            "changed_prediction": "prediction.json",
            "changed_actual": "actual.json",
            "changed_comparison": "comparison.json",
        }
        rejected = {*altered_files, "wrong_issuance_head", "duplicate_journal"}
        cases = (
            *altered_files, "wrong_issuance_head", "duplicate_journal", "actual_at_cutoff",
            "actual_after_cutoff", "issuance_only", "omitted_not_recorded_case",
        )
        for case in cases:
            folder = scratch / case
            copy = folder / "journal"
            shutil.copytree(journal, copy)
            study = {**manifest, "cases": [{**item} for item in manifest["cases"]]}
            study["cases"][0]["journal"] = "journal"
            if case in altered_files:
                path = copy / altered_files[case]
                path.write_bytes(path.read_bytes() + b" ")
            elif case == "wrong_issuance_head":
                study["cases"][0]["issued_head"] = "0" * 64
            elif case == "duplicate_journal":
                study["cases"].append({**study["cases"][0], "journal": "./journal"})
            elif case == "actual_at_cutoff":
                study["recorded_by"] = actual_recorded_at
            elif case == "actual_after_cutoff":
                study["recorded_by"] = json.loads(events[0])["recorded_at"]
            elif case == "issuance_only":
                (copy / "events.jsonl").write_text(events[0] + "\n", encoding="utf-8")
                for name in ("actual.json", "comparison.json"):
                    (copy / name).unlink()
            else:
                study["cases"] = [item for item in study["cases"] if item["status"] != "not_recorded"]
            path = folder / "study.json"
            data = (json.dumps(study, indent=2) + "\n").encode("utf-8")
            path.write_bytes(data)
            output = folder / "result.json"
            result = invoke(checkout, "codbeing.research_study", path, "--output", output)
            row = {"case": case, "exit_code": result.returncode, "output_created": output.exists()}
            if case in rejected:
                if result.returncode != 2 or output.exists():
                    raise AssertionError(f"invalid evidence did not fail without output: {case}")
            else:
                if result.returncode != 0:
                    raise AssertionError(f"valid control failed: {case}")
                report = json.loads(output.read_bytes())
                status = {
                    "actual_at_cutoff": "compared",
                    "actual_after_cutoff": "recorded_after_cutoff",
                    "issuance_only": "awaiting_actual",
                    "omitted_not_recorded_case": "compared",
                }[case]
                eligible = 2 if case == "omitted_not_recorded_case" else 3
                if report["outcomes"][status] != 1 or report["eligible"] != eligible:
                    raise AssertionError(f"unexpected result classification: {case}")
                has_result = status == "compared"
                if (report["coverage"] != 1 / eligible
                        or report["verified_correct_per_eligible"]["existing"] != int(has_result) / eligible
                        or report["paired_complete_case_accuracy"]["existing"] != (1.0 if has_result else None)):
                    raise AssertionError(f"unexpected denominator or score: {case}")
                if report["manifest_sha256"] != sha(data):
                    raise AssertionError("report did not identify the exact manifest bytes")
                if case == "issuance_only":
                    anchor = invoke(
                        checkout, "codbeing.prospective", "verify", copy, "--expected-head", FINAL_HEAD,
                    )
                    if anchor.returncode != 2 or "head differs" not in anchor.stderr:
                        raise AssertionError("final anchor did not detect a missing later event")
                    row["final_head_exit_code"] = anchor.returncode
                row["summary"] = report
            rows.append(row)
    return {
        "data_origin": "synthetic", "source_manifest_sha256": sha((checkout / FIXTURE).read_bytes()),
        "source_summary_sha256": sha(expected), "expected_final_head": FINAL_HEAD, "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True, help="clean export of public Codbeing")
    parser.add_argument("--output", type=Path, required=True, help="new JSON report")
    args = parser.parse_args()
    report = run(args.checkout.resolve())
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
