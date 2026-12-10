from research.w25.prospective_outages import CHANGE_STEP, missing_steps
from research.w25.prospective_sequential import generate


def test_delayed_abrupt_change_preserves_the_random_draws():
    persistent = generate("persistent", 7)
    immediate = generate("abrupt_reversal", 7)
    shifted = generate("abrupt_reversal", 7, change_step=CHANGE_STEP)

    for base, original, delayed in zip(persistent, immediate, shifted, strict=True):
        assert base.tag == original.tag == delayed.tag
        assert delayed == (base if base.step < CHANGE_STEP else original)


def test_matched_count_temporal_masks():
    cases = generate("persistent", 7)
    random = missing_steps(cases, 7, "distributed")
    assert len(random) == 24
    assert all(len(random.intersection(range(start, start + 8))) == 2 for start in range(0, 96, 8))
    assert missing_steps(cases, 7, "complete") == set()
    assert missing_steps(cases, 7, "before") == set(range(8, 32))
    assert missing_steps(cases, 7, "across") == set(range(20, 44))
    assert missing_steps(cases, 7, "after") == set(range(32, 56))
