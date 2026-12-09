from codbeing.research_backtest import TEST_SIZE, evaluate
from codbeing.research_cycle import build_model


def test_holdout_trace_replays_and_has_no_training_ids():
    trial = evaluate("persistent_signal", 7)
    assert trial == evaluate("persistent_signal", 7)
    ids = {row["id"] for row in trial["training"]}
    assert len(trial["decisions"]) == TEST_SIZE
    assert trial["coverage"] == 1
    for row in trial["decisions"]:
        card = row["prediction"]
        assert row["scenario"]["id"] not in ids
        assert set(card["evidence_ids"]) <= ids
        assert card["model_id"] == build_model(trial["training"])["model_id"]
        assert card["predicted_at"] < row["actual"]["recorded_at"]


def test_unseen_conditions_remain_in_eligible_denominator():
    trial = evaluate("unseen_context", 0)
    assert trial["coverage"] == 0
    assert trial["accuracy_on_answered"] is None
    assert trial["majority_accuracy_on_answered"] is None
    assert trial["correct_per_eligible_case"] == 0
    assert trial["majority_accuracy"] > 0
    assert len(trial["decisions"]) == TEST_SIZE
    assert all(row["prediction"] is None for row in trial["decisions"])
