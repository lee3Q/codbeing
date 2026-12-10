from dataclasses import replace

from research.w25.prospective_sequential import Case, forecast, generate


def test_delayed_outcome_can_change_forecast_only_at_release():
    first = Case(0, "favorable", "take")
    changed = [replace(first, action="skip")]
    before_release = Case(4, "favorable", "take")
    at_release = Case(5, "favorable", "take")
    assert forecast([first], before_release, "rolling", 4) == forecast(changed, before_release, "rolling", 4)
    original = forecast([first, at_release], at_release, "rolling", 4)
    assert original["evidence_steps"] == [0]
    assert original["action"] == "take"
    assert forecast(changed, at_release, "rolling", 4)["action"] == "skip"


def test_shift_pairs_share_tags_and_warmup_but_reverse_later_labels():
    stable = generate("persistent", 7)
    flipped = generate("abrupt_reversal", 7)
    assert [(c.step, c.tag) for c in stable] == [(c.step, c.tag) for c in flipped]
    assert all((a.action == b.action) == (a.step < 0) for a, b in zip(stable, flipped, strict=True))
