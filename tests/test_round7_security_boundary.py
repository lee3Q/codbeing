from __future__ import annotations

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
