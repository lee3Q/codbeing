from itertools import product

from research.w25.prospective_bounds import evaluate


def test_bounds_match_exhaustive_hidden_label_completions():
    predictions = ["take", "skip", None, "skip", None]
    observed = ["take", None, None, "take", "skip"]
    result = evaluate(predictions, observed)
    possible_scores = [
        sum(prediction == actual for prediction, actual in zip(
            predictions, ["take", first, second, "take", "skip"], strict=True
        )) / len(predictions)
        for first, second in product(("take", "skip"), repeat=2)
    ]

    assert result["lower_bound"] == min(possible_scores) == 1 / 5
    assert result["upper_bound"] == max(possible_scores) == 2 / 5
    assert result["all_hidden_upper_bound"] == 3 / 5
    assert result["visible_correct_per_eligible"] == 1 / 3
    assert result["visible_accuracy_on_answered"] == 1 / 2


def test_no_visible_answers_keeps_bounds_and_undefined_accuracy():
    result = evaluate([None, "take", None], ["skip", None, None])

    assert result["visible_accuracy_on_answered"] is None
    assert result["visible_correct_per_eligible"] == 0
    assert (result["lower_bound"], result["upper_bound"]) == (0, 1 / 3)
