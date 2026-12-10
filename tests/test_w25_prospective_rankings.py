from itertools import product

from codbeing.research_backtest import CHOICES
from research.w25.prospective_rankings import paired_bounds, rank


def test_paired_bounds_match_every_hidden_completion():
    take, skip = CHOICES
    first = [take, take, take, None, take, None]
    second = [skip, take, None, skip, skip, None]
    scores = [
        sum(a == actual for a, actual in zip(first, (take, *hidden), strict=True))
        - sum(b == actual for b, actual in zip(second, (take, *hidden), strict=True))
        for hidden in product(CHOICES, repeat=5)
    ]
    low, high, visible_delta, visible = paired_bounds(first, second, [take, *([None] * 5)])

    assert (low, high) == (min(scores), max(scores)) == (-1, 3)
    assert (visible_delta, visible) == (1, 1)


def test_shared_hidden_correctness_cancels_and_zero_endpoints_are_undetermined():
    take, skip = CHOICES
    assert paired_bounds([take, skip, None], [take, skip, None], [None] * 3) == (0, 0, 0, 0)
    assert rank(0, 0) == "tie"
    assert rank(0, 1) == rank(-1, 0) == "undetermined"
    assert rank(1, 2) == "a"
    assert rank(-2, -1) == "b"
