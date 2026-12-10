from codbeing.research_backtest import CHOICES
from research.w25.prospective_missingness import BLOCK_SIZE, withheld_steps
from research.w25.prospective_sequential import Case


def test_equal_block_counts_and_only_preferred_outcomes_when_available():
    cases = [Case(-1, "favorable", CHOICES[0])] + [
        Case(step, "favorable", CHOICES[step % 2]) for step in range(2 * BLOCK_SIZE)
    ]
    for mode in ("random", "hide_take_first", "hide_skip_first"):
        hidden = withheld_steps(cases, 3, 2, mode)
        assert -1 not in hidden
        assert sum(step < BLOCK_SIZE for step in hidden) == 2
        assert sum(step >= BLOCK_SIZE for step in hidden) == 2
        assert hidden == withheld_steps(cases, 3, 2, mode)
    assert all(step % 2 == 0 for step in withheld_steps(cases, 3, 2, "hide_take_first"))
    assert all(step % 2 == 1 for step in withheld_steps(cases, 3, 2, "hide_skip_first"))


def test_random_and_biased_masks_fall_back_without_changing_count():
    cases = [Case(step, "favorable", CHOICES[0]) for step in range(BLOCK_SIZE)]
    assert withheld_steps(cases, 3, 4, "random") == withheld_steps(cases, 3, 4, "hide_skip_first")
