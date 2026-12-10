from research.w25.prospective_gates import SEMANTIC_TAGS, consensus
from research.w25.prospective_metadata import TAG


def test_consensus_abstains_on_disagreement_and_ignores_id_order():
    evidence = [
        {"id": "a", "conditions": ["favorable"], "action": "take"},
        {"id": "b", "conditions": ["favorable"], "action": "skip"},
    ]
    assert consensus(evidence, ["favorable"]) == (None, "conflicting_top_actions")
    assert consensus(reversed(evidence), ["favorable"]) == (None, "conflicting_top_actions")
    assert consensus(evidence[:1], ["favorable"]) == ("take", "answered")


def test_semantic_gate_excludes_nuisance_only_overlap():
    evidence = [{"conditions": ["favorable", TAG], "action": "take"}]
    assert consensus(evidence, ["new_domain", TAG]) == ("take", "answered")
    assert consensus(evidence, ["new_domain", TAG], SEMANTIC_TAGS) == (None, "no_overlap")
    assert consensus(evidence, ["favorable", TAG], SEMANTIC_TAGS) == ("take", "answered")
