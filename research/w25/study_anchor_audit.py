"""Compare manifest anchoring and journal anchoring on public synthetic inputs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .study_replay_audit import FINAL_HEAD, FIXTURE, JOURNAL, SUMMARY, invoke, sha


def encode(document):
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


def run(before, after):
    fixture = (before / FIXTURE).read_bytes()
    expected = (before / SUMMARY).read_bytes()
    manifest = json.loads(fixture)
    cases = []
    with TemporaryDirectory(prefix="w25-study-anchor-") as temp:
        folder = Path(temp)
        journal = folder / "journal"
        shutil.copytree(before / JOURNAL, journal)
        manifest["cases"][0]["journal"] = "journal"
        reserved = encode(manifest)
        anchor = sha(reserved)

        def check(name, checkout, data, expected_code, pin=None, error=None):
            path = folder / "manifest.json"
            path.write_bytes(data)
            output = folder / f"{name}.json"
            arguments = [path, "--output", output]
            if pin is not None:
                arguments.extend(("--expected-manifest-sha256", pin))
            result = invoke(checkout, "codbeing.research_study", *arguments)
            if (result.returncode != expected_code or output.exists() != (expected_code == 0)
                    or (error is not None and error not in result.stderr)):
                raise AssertionError(f"unexpected result for {name}: {result.returncode}")
            row = {"case": name, "exit_code": result.returncode, "output_created": output.exists()}
            if output.exists():
                summary = json.loads(output.read_bytes())
                row.update(eligible=summary["eligible"], outcomes=summary["outcomes"],
                           correct=summary["verified_correct_per_eligible"]["existing"])
            cases.append(row)
            return row

        public_output = folder / "committed-fixture.json"
        published = invoke(after, "codbeing.research_study", FIXTURE,
                           "--expected-manifest-sha256", sha(fixture), "--output", public_output)
        if published.returncode != 0 or public_output.read_bytes() != expected:
            raise AssertionError("pin altered the committed control's output")
        cases.append({"case": "committed_fixture_pin", "exit_code": 0, "byte_equal": True})

        trimmed = {**manifest, "cases": manifest["cases"][:-1]}
        assert check("original_pinned", after, reserved, 0, anchor)["correct"] == 1 / 3
        assert check("omission_before", before, encode(trimmed), 0)["correct"] == 1 / 2
        assert check("omission_unpinned", after, encode(trimmed), 0)["correct"] == 1 / 2
        check("omission_pinned", after, encode(trimmed), 2, anchor, "SHA-256 differs")
        check("wrong_digest_before_parse", after, b"{", 2, anchor, "SHA-256 differs")
        invalid_issuance = {**manifest, "cases": [
            {**manifest["cases"][0], "issued_head": "0" * 64}, *manifest["cases"][1:],
        ]}
        data = encode(invalid_issuance)
        check("valid_manifest_pin_wrong_issuance", after, data, 2, sha(data), "evidence failed validation")

        complete = invoke(after, "codbeing.prospective", "verify", journal, "--expected-head", FINAL_HEAD)
        if complete.returncode != 0 or json.loads(complete.stdout)["status"] != "compared":
            raise AssertionError("original final anchor failed")
        cases.append({"case": "complete_final_head", "exit_code": 0})
        events = journal / "events.jsonl"
        events.write_text(events.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
        for item in ("actual.json", "comparison.json"):
            (journal / item).unlink()
        row = check("pinned_manifest_missing_outcome", after, reserved, 0, anchor)
        if row["eligible"] != 3 or row["outcomes"]["awaiting_actual"] != 1:
            raise AssertionError("missing outcome did not remain eligible")
        incomplete = invoke(after, "codbeing.prospective", "verify", journal, "--expected-head", FINAL_HEAD)
        if incomplete.returncode != 2 or "head differs" not in incomplete.stderr:
            raise AssertionError("final anchor did not detect a missing later event")
        cases.append({"case": "missing_later_event_final_head", "exit_code": 2})
    return {
        "data_origin": "synthetic", "fixture_sha256": sha(fixture), "expected_final_head": FINAL_HEAD,
        "comparison_manifest_sha256": anchor, "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    after = Path(__file__).resolve().parents[2]
    report = run(args.before.resolve(), after)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
