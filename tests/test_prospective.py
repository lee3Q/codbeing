"""Prospective publication and later comparison use a real append-only order."""

import json
import fcntl
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import codbeing.prospective as prospective_module
from codbeing.prospective import ProspectiveJournal, main


ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "examples" / "synthetic-cycle"


def inputs():
    return (json.loads((CASE / "decisions.json").read_text()),
            json.loads((CASE / "scenario.json").read_text()))


def test_issued_prediction_precedes_later_choice_and_can_be_replayed(tmp_path):
    first = datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc)
    times = iter((first, first + timedelta(seconds=1)))
    journal = ProspectiveJournal(tmp_path / "journal", now=lambda: next(times))
    card = journal.issue(*inputs())
    issued = journal.verify()
    assert issued["status"] == "awaiting_actual"
    assert card["predicted_at"] == first.isoformat()
    result = journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")
    compared = journal.verify()
    assert result["action_match"] is True
    assert compared["status"] == "compared"
    assert compared["head"] != issued["head"]
    assert journal.verify(expected_head=compared["head"]) == compared
    with pytest.raises(ValueError, match="already been recorded"):
        journal.record_actual("another action", "another reason")


def test_tampering_and_backdated_actual_are_rejected(tmp_path):
    fixed = datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc)
    journal = ProspectiveJournal(tmp_path / "journal", now=lambda: fixed)
    journal.issue(*inputs())
    with pytest.raises(ValueError, match="after prediction"):
        journal.record_actual("A", "B")
    prediction = journal.directory / "prediction.json"
    prediction.write_text(prediction.read_text().replace("moderate", "high"))
    with pytest.raises(ValueError, match="evidence file changed"):
        journal.verify()


def test_verify_reports_missing_event_evidence_as_journal_error(tmp_path):
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.issue(*inputs())
    (journal.directory / "records.json").unlink()

    with pytest.raises(ValueError, match="evidence file unavailable: records.json"):
        journal.verify()


def test_verify_wraps_recursive_event_json_failure(tmp_path, monkeypatch):
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.directory.mkdir()
    (journal.directory / "events.jsonl").write_text("{}\n", encoding="utf-8")

    def fail_json_loads(*args, **kwargs):
        raise RecursionError("simulated recursive JSON")

    monkeypatch.setattr(prospective_module.json, "loads", fail_json_loads)
    with pytest.raises(ValueError, match="invalid prospective event JSON"):
        journal.verify()


def test_verify_detects_evidence_replaced_during_replay(tmp_path, monkeypatch):
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.issue(*inputs())
    original_read = prospective_module._read
    replaced = False

    def read_and_replace(path):
        nonlocal replaced
        value = original_read(path)
        if path.name == "records.json" and not replaced:
            replaced = True
            changed = list(value)
            changed[0] = dict(changed[0], reason=changed[0]["reason"] + " changed")
            path.write_text(json.dumps(changed), encoding="utf-8")
        return value

    monkeypatch.setattr(prospective_module, "_read", read_and_replace)
    with pytest.raises(ValueError, match="evidence file changed: records.json"):
        journal.verify()


def test_cli_action_is_not_confused_with_subcommand(tmp_path, capsys):
    directory = tmp_path / "journal"
    assert main(["issue", str(CASE / "decisions.json"), str(CASE / "scenario.json"), str(directory)]) == 0
    capsys.readouterr()
    assert main(["record-actual", str(directory), "--action", "Take a short trial", "--reason", "Time is limited"]) == 0
    assert json.loads(capsys.readouterr().out)["actual_action"] == "Take a short trial"
    assert main(["verify", str(directory)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "compared"


def test_invalid_issue_does_not_create_journal(tmp_path):
    directory = tmp_path / "journal"
    with pytest.raises(ValueError, match="records"):
        ProspectiveJournal(directory).issue([], inputs()[1])
    assert not directory.exists()


def test_issue_rejects_nonfinite_json_before_publishing(tmp_path):
    records, scenario = inputs()
    records[0]["untrusted_note"] = float("nan")
    directory = tmp_path / "journal"

    with pytest.raises(ValueError, match="Out of range float values"):
        ProspectiveJournal(directory).issue(records, scenario)
    assert not directory.exists()


def test_verify_waits_for_an_exclusive_actual_append_lock(tmp_path):
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.issue(*inputs())
    events_path = journal.directory / "events.jsonl"
    finished = threading.Event()
    result = []

    with events_path.open("r+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)

        def verify():
            result.append(journal.verify()["status"])
            finished.set()

        thread = threading.Thread(target=verify)
        thread.start()
        assert not finished.wait(timeout=0.1)
        fcntl.flock(stream, fcntl.LOCK_UN)

    assert finished.wait(timeout=2)
    thread.join(timeout=2)
    assert result == ["awaiting_actual"]


def test_verify_holds_shared_lock_through_evidence_replay(tmp_path, monkeypatch):
    journal = ProspectiveJournal(tmp_path / "journal")
    journal.issue(*inputs())
    original_read = prospective_module._read
    replay_started = threading.Event()
    release_replay = threading.Event()
    record_finished = threading.Event()

    def delayed_read(path):
        if path.name == "records.json" and not replay_started.is_set():
            replay_started.set()
            assert release_replay.wait(timeout=2)
        return original_read(path)

    monkeypatch.setattr(prospective_module, "_read", delayed_read)
    verification = []
    verifier = threading.Thread(target=lambda: verification.append(journal.verify()["status"]))
    verifier.start()
    assert replay_started.wait(timeout=2)

    def record():
        journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")
        record_finished.set()

    recorder = threading.Thread(target=record)
    recorder.start()
    assert not record_finished.wait(timeout=0.1)
    release_replay.set()
    verifier.join(timeout=2)
    recorder.join(timeout=2)
    assert verification == ["awaiting_actual"]
    assert record_finished.is_set()


def test_issue_failure_does_not_publish_partial_journal(tmp_path, monkeypatch):
    directory = tmp_path / "journal"
    original_write_new = prospective_module._write_new
    calls = 0

    def fail_after_first_write(path, value):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated disk failure")
        original_write_new(path, value)

    monkeypatch.setattr(prospective_module, "_write_new", fail_after_first_write)
    with pytest.raises(OSError, match="simulated disk failure"):
        ProspectiveJournal(directory).issue(*inputs())
    assert not directory.exists()
    assert not list(tmp_path.glob(".journal-*"))


def test_issue_rejects_symlinked_journal_path(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "journal"
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="must not contain symlinks"):
        ProspectiveJournal(link).issue(*inputs())
    assert not (outside / "events.jsonl").exists()


def test_record_actual_recovers_when_event_append_is_interrupted(tmp_path, monkeypatch):
    first = datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc)
    times = iter((first, first + timedelta(seconds=1)))
    journal = ProspectiveJournal(tmp_path / "journal", now=lambda: next(times))
    journal.issue(*inputs())
    original_event = journal._event
    failed = True

    def fail_once(*args, **kwargs):
        nonlocal failed
        if failed:
            failed = False
            raise OSError("simulated event append failure")
        return original_event(*args, **kwargs)

    monkeypatch.setattr(journal, "_event", fail_once)
    with pytest.raises(OSError, match="simulated event append failure"):
        journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")

    monkeypatch.setattr(journal, "_event", original_event)
    recovered = journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")
    assert recovered["action_match"] is True
    assert journal.verify()["status"] == "compared"


def test_record_actual_recovers_when_comparison_write_is_interrupted(tmp_path, monkeypatch):
    first = datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc)
    times = iter((first, first + timedelta(seconds=1)))
    journal = ProspectiveJournal(tmp_path / "journal", now=lambda: next(times))
    journal.issue(*inputs())
    original_write_new = prospective_module._write_new

    def fail_comparison(path, value):
        if path.name == "comparison.json":
            raise OSError("simulated comparison failure")
        return original_write_new(path, value)

    monkeypatch.setattr(prospective_module, "_write_new", fail_comparison)
    with pytest.raises(OSError, match="simulated comparison failure"):
        journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")
    assert (journal.directory / "actual.json").exists()
    assert not (journal.directory / "comparison.json").exists()

    monkeypatch.setattr(prospective_module, "_write_new", original_write_new)
    recovered = journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")
    assert recovered["action_match"] is True
    assert journal.verify()["status"] == "compared"


def test_concurrent_record_actual_calls_commit_once(tmp_path):
    first = datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc)
    times = iter((first, first + timedelta(seconds=1)))
    journal = ProspectiveJournal(tmp_path / "journal", now=lambda: next(times))
    journal.issue(*inputs())

    def record():
        try:
            return ("ok", journal.record_actual("Try a two-week limited commitment", "A short trial is manageable"))
        except ValueError as error:
            return ("error", str(error))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: record(), range(2)))
    assert [kind for kind, _ in results].count("ok") == 1
    assert [kind for kind, _ in results].count("error") == 1
    assert journal.verify()["status"] == "compared"


def test_distinct_journal_instances_serialize_record_actual(tmp_path):
    first = datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc)
    publisher = ProspectiveJournal(tmp_path / "journal", now=lambda: first)
    publisher.issue(*inputs())
    journal_a = ProspectiveJournal(publisher.directory, now=lambda: first + timedelta(seconds=1))
    journal_b = ProspectiveJournal(publisher.directory, now=lambda: first + timedelta(seconds=1))

    def record(journal):
        try:
            journal.record_actual("Try a two-week limited commitment", "A short trial is manageable")
            return "ok"
        except ValueError:
            return "error"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(record, (journal_a, journal_b)))
    assert results.count("ok") == 1
    assert results.count("error") == 1
    assert publisher.verify()["status"] == "compared"
