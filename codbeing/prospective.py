"""Issue a frozen prediction before accepting a later actual choice."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from codbeing.research_cycle import _read, _text, _timestamp, build_model, compare, predict


GENESIS = "0" * 64


def _bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _hash(value: Any) -> str:
    return hashlib.sha256(_bytes(value)).hexdigest()


def _write_new(path: Path, value: Any) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}-",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _reject_nonfinite_json(value: str) -> None:
    raise ValueError(f"non-finite JSON constant is not allowed: {value}")


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


class ProspectiveJournal:
    """Local two-event journal; file creation and timestamps are controlled here."""

    def __init__(self, directory: Path, *, now: Callable[[], datetime] | None = None):
        self.directory = Path(directory).expanduser()
        if not self.directory.is_absolute():
            self.directory = Path.cwd() / self.directory
        self._validate_directory_path()
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()

    def _validate_directory_path(self) -> None:
        """Reject an existing symlink in the journal path before any writes."""
        current = Path(self.directory.anchor)
        for component in self.directory.parts[1:]:
            current /= component
            if current.is_symlink():
                raise ValueError("prospective journal path must not contain symlinks")

    def _events_path(self) -> Path:
        self._validate_directory_path()
        path = self.directory / "events.jsonl"
        if path.is_symlink():
            raise ValueError("prospective journal events path must not be a symlink")
        return path

    def _evidence_path(self, name: str) -> Path:
        path = self.directory / name
        if path.is_symlink():
            raise ValueError(f"prospective journal evidence file must not be a symlink: {name}")
        return path

    def _event(
        self,
        sequence: int,
        previous: str,
        kind: str,
        files: list[str],
        recorded_at: str,
        *,
        directory: Path | None = None,
    ) -> dict[str, Any]:
        evidence_directory = self.directory if directory is None else directory
        event = {"sequence": sequence, "previous_hash": previous, "kind": kind,
                 "recorded_at": recorded_at,
                 "files": {name: hashlib.sha256((evidence_directory / name).read_bytes()).hexdigest() for name in files}}
        event["event_hash"] = _hash(event)
        return event

    def _events(self, *, shared_lock: bool = False) -> list[dict[str, Any]]:
        path = self._events_path()
        if not path.is_file():
            raise ValueError("prediction has not been issued")
        if shared_lock:
            with path.open("r", encoding="utf-8") as stream:
                fcntl.flock(stream, fcntl.LOCK_SH)
                raw = stream.read()
        else:
            raw = path.read_text(encoding="utf-8")
        if raw and not raw.endswith("\n"):
            raise ValueError("incomplete prospective event tail")
        lines = raw.splitlines()
        if not lines or len(lines) > 2:
            raise ValueError("invalid event count")
        events, previous = [], GENESIS
        for index, line in enumerate(lines, 1):
            try:
                event = json.loads(
                    line,
                    object_pairs_hook=_object_without_duplicate_keys,
                    parse_constant=_reject_nonfinite_json,
                )
            except (json.JSONDecodeError, RecursionError, UnicodeError) as error:
                raise ValueError("invalid prospective event JSON") from error
            if not isinstance(event, dict) or not isinstance(event.get("files"), dict):
                raise ValueError("invalid prospective event structure")
            if (event.get("sequence") != index or event.get("previous_hash") != previous
                or event.get("event_hash") != _hash({key: value for key, value in event.items() if key != "event_hash"})
                or event.get("kind") != ("prediction_issued" if index == 1 else "actual_recorded")):
                raise ValueError("broken prospective event chain")
            for name, digest in event.get("files", {}).items():
                if name not in ("records.json", "scenario.json", "model.json", "prediction.json", "actual.json", "comparison.json"):
                    raise ValueError("unexpected evidence file")
                try:
                    actual_digest = hashlib.sha256(self._evidence_path(name).read_bytes()).hexdigest()
                except OSError as error:
                    raise ValueError(f"evidence file unavailable: {name}") from error
                if actual_digest != digest:
                    raise ValueError(f"evidence file changed: {name}")
            previous = event["event_hash"]
            events.append(event)
        if set(events[0]["files"]) != {"records.json", "scenario.json", "model.json", "prediction.json"}:
            raise ValueError("incomplete prediction evidence")
        if len(events) == 2 and set(events[1]["files"]) != {"actual.json", "comparison.json"}:
            raise ValueError("incomplete actual evidence")
        return events

    def issue(self, records: Any, scenario: Any) -> dict[str, Any]:
        timestamp = self.now().astimezone(timezone.utc).isoformat()
        model = build_model(records)
        card = predict(model, scenario, predicted_at=timestamp)
        self._validate_directory_path()
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        self._validate_directory_path()
        if os.path.lexists(self.directory):
            raise FileExistsError(self.directory)
        staging = Path(tempfile.mkdtemp(prefix=f".{self.directory.name}-", dir=self.directory.parent))
        try:
            for name, value in (("records.json", records), ("scenario.json", scenario),
                                ("model.json", model), ("prediction.json", card)):
                _write_new(staging / name, value)
            event = self._event(
                1,
                GENESIS,
                "prediction_issued",
                ["records.json", "scenario.json", "model.json", "prediction.json"],
                timestamp,
                directory=staging,
            )
            with (staging / "events.jsonl").open("x", encoding="utf-8") as stream:
                stream.write(_bytes(event).decode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            staging.rename(self.directory)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return card

    def record_actual(self, action: str, reason: str) -> dict[str, Any]:
        with self._lock:
            events_path = self._events_path()
            if not events_path.is_file():
                return self._record_actual(action, reason)
            with events_path.open("r+", encoding="utf-8") as lock_stream:
                fcntl.flock(lock_stream, fcntl.LOCK_EX)
                try:
                    return self._record_actual(action, reason)
                finally:
                    fcntl.flock(lock_stream, fcntl.LOCK_UN)

    def _record_actual(self, action: str, reason: str) -> dict[str, Any]:
        action = _text(action, "actual.action")
        reason = _text(reason, "actual.reason")
        events = self._events()
        if len(events) != 1:
            raise ValueError("actual choice has already been recorded")
        card = _read(self.directory / "prediction.json")
        actual_path = self._evidence_path("actual.json")
        comparison_path = self._evidence_path("comparison.json")
        if comparison_path.exists() and not actual_path.exists():
            raise ValueError("incomplete actual evidence")
        if actual_path.exists():
            try:
                actual = _read(actual_path)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
                raise ValueError("incomplete actual evidence") from error
            if (not isinstance(actual, dict)
                    or actual.get("scenario_id") != card.get("scenario_id")
                    or actual.get("action") != action
                    or actual.get("reason") != reason):
                raise ValueError("incomplete actual evidence does not match the requested choice")
            timestamp = _text(actual.get("recorded_at"), "actual.recorded_at")
            if _timestamp(timestamp, "recorded_at") <= _timestamp(events[0]["recorded_at"], "issued_at"):
                raise ValueError("actual choice must be entered after prediction issuance")
            comparison = compare(card, actual)
            if comparison_path.exists():
                try:
                    if _read(comparison_path) != comparison:
                        raise ValueError("comparison does not reproduce")
                except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
                    raise ValueError("comparison does not reproduce") from error
            else:
                _write_new(comparison_path, comparison)
        else:
            timestamp = self.now().astimezone(timezone.utc).isoformat()
            if _timestamp(timestamp, "recorded_at") <= _timestamp(events[0]["recorded_at"], "issued_at"):
                raise ValueError("actual choice must be entered after prediction issuance")
            actual = {"scenario_id": card["scenario_id"], "recorded_at": timestamp,
                      "action": action, "reason": reason}
            comparison = compare(card, actual)
            _write_new(actual_path, actual)
            _write_new(comparison_path, comparison)
        event = self._event(2, events[0]["event_hash"], "actual_recorded",
                            ["actual.json", "comparison.json"], timestamp)
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(_bytes(event).decode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        return comparison

    def verify(self, *, expected_head: str | None = None) -> dict[str, Any]:
        events_path = self._events_path()
        with events_path.open("r+", encoding="utf-8") as lock_stream:
            # Keep the shared event-log lock until all evidence has been
            # replayed. Otherwise record_actual() can commit between the
            # event read and the final status, returning a stale result.
            fcntl.flock(lock_stream, fcntl.LOCK_SH)
            try:
                events = self._events()
                model = build_model(_read(self.directory / "records.json"))
                if model != _read(self.directory / "model.json"):
                    raise ValueError("model does not reproduce")
                card = predict(model, _read(self.directory / "scenario.json"),
                               predicted_at=events[0]["recorded_at"])
                if card != _read(self.directory / "prediction.json"):
                    raise ValueError("prediction does not reproduce")
                if len(events) == 2:
                    if _timestamp(events[1]["recorded_at"], "actual_recorded_at") <= _timestamp(events[0]["recorded_at"], "issued_at"):
                        raise ValueError("event order and timestamps disagree")
                    if compare(card, _read(self.directory / "actual.json")) != _read(self.directory / "comparison.json"):
                        raise ValueError("comparison does not reproduce")
                self._events()
                head = events[-1]["event_hash"]
                if expected_head is not None and head != expected_head:
                    raise ValueError("journal head differs from external anchor")
                return {"status": "compared" if len(events) == 2 else "awaiting_actual",
                        "model_id": model["model_id"], "prediction_id": card["prediction_id"], "head": head}
            finally:
                fcntl.flock(lock_stream, fcntl.LOCK_UN)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    issue = sub.add_parser("issue")
    issue.add_argument("records", type=Path)
    issue.add_argument("scenario", type=Path)
    issue.add_argument("directory", type=Path)
    actual = sub.add_parser("record-actual")
    actual.add_argument("directory", type=Path)
    actual.add_argument("--action", dest="decision_action", required=True)
    actual.add_argument("--reason", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("directory", type=Path)
    verify.add_argument("--expected-head")
    args = parser.parse_args(argv)
    try:
        journal = ProspectiveJournal(args.directory)
        if args.command == "issue":
            result = journal.issue(_read(args.records), _read(args.scenario))
        elif args.command == "record-actual":
            result = journal.record_actual(args.decision_action, args.reason)
        else:
            result = journal.verify(expected_head=args.expected_head)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        parser.exit(2, f"prospective journal error: {error}\n")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
