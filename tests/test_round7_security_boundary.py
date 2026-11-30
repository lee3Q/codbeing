from __future__ import annotations

import hashlib
import json
import math

import pytest

from codbeing.evidence_ledger import EvidenceLedger, LedgerError


def test_ledger_converts_embedded_nul_paths_to_domain_errors(tmp_path) -> None:
    evidence = tmp_path / "seed.yaml"
    evidence.write_text("goal: preserve evidence\n", encoding="utf-8")
    ledger = EvidenceLedger(tmp_path, tmp_path / "evidence.jsonl")

    with pytest.raises(LedgerError, match="workspace-relative"):
        ledger.append("seed", path="seed.yaml\x00outside")


def test_ledger_rejects_nonfinite_event_details_before_persisting_them(tmp_path) -> None:
    evidence = tmp_path / "seed.yaml"
    evidence.write_text("goal: preserve evidence\n", encoding="utf-8")
    ledger = EvidenceLedger(tmp_path, tmp_path / "evidence.jsonl")

    with pytest.raises(LedgerError, match="finite JSON"):
        ledger.append("seed", path="seed.yaml", details={"untrusted": math.nan})

    assert not ledger.ledger.exists()


def test_ledger_rejects_symlinked_evidence_paths(tmp_path) -> None:
    outside = tmp_path.parent / "outside-seed.yaml"
    outside.write_text("outside\n", encoding="utf-8")
    link = tmp_path / "seed.yaml"
    link.symlink_to(outside)
    ledger = EvidenceLedger(tmp_path, tmp_path / "evidence.jsonl")

    with pytest.raises(LedgerError, match="symlinks are not allowed"):
        ledger.append("seed", path="seed.yaml")

    ledger_target = tmp_path / "actual-ledger.jsonl"
    ledger_link = tmp_path / "ledger-link.jsonl"
    ledger_link.symlink_to(ledger_target)
    with pytest.raises(LedgerError, match="ledger must not be a symlink"):
        EvidenceLedger(tmp_path, ledger_link)


def test_ledger_rejects_symlinked_ledger_parent(tmp_path) -> None:
    real_parent = tmp_path / "real"
    real_parent.mkdir()
    (tmp_path / "ledger-parent").symlink_to(real_parent, target_is_directory=True)

    with pytest.raises(LedgerError, match="ledger path must not contain symlinks"):
        EvidenceLedger(tmp_path, tmp_path / "ledger-parent" / "events.jsonl")


def test_ledger_rejects_boolean_receipt_exit_code(tmp_path) -> None:
    ledger_path = tmp_path / "evidence.jsonl"
    seed = tmp_path / "seed.yaml"
    seed.write_text("goal: preserve evidence\n", encoding="utf-8")
    ledger = EvidenceLedger(tmp_path, ledger_path)
    ledger.append("seed", path="seed.yaml")
    ledger.append("acceptance_criterion", ac_id="3", text="Record evidence")
    ledger.run("3", ["missing-command-for-test"], "receipt.json")

    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    event = json.loads(lines[-1])
    receipt_path = tmp_path / event["file"]["path"]
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["exit_code"] = True
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    event["file"]["sha256"] = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    event["exit_code"] = True
    event["event_hash"] = hashlib.sha256(
        json.dumps({key: value for key, value in event.items() if key != "event_hash"},
                   ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    lines[-1] = json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n"
    ledger_path.write_text("\n".join(lines), encoding="utf-8")

    with pytest.raises(LedgerError, match="invalid process receipt"):
        ledger.verify()


def test_ledger_rejects_duplicate_event_keys_even_when_values_match(tmp_path) -> None:
    evidence = tmp_path / "seed.yaml"
    evidence.write_text("goal: preserve evidence\n", encoding="utf-8")
    ledger_path = tmp_path / "evidence.jsonl"
    ledger = EvidenceLedger(tmp_path, ledger_path)
    ledger.append("seed", path="seed.yaml")

    line = ledger_path.read_text(encoding="utf-8")
    assert '"kind":"seed"' in line
    ledger_path.write_text(line.replace('"kind":"seed"', '"kind":"seed","kind":"seed"', 1), encoding="utf-8")

    with pytest.raises(LedgerError, match="invalid JSON"):
        ledger.verify()
