from collections import Counter
from fractions import Fraction

from research.w25.prospective_votes import choose


def test_vote_threshold_is_exact_and_tied_actions_abstain():
    votes = Counter({"take": 2, "skip": 1})
    assert choose(votes, Fraction(2, 3), 1) == ("take", "answered")
    assert choose(votes, Fraction(3, 4), 1) == (None, "below_threshold")
    assert choose(Counter({"take": 3, "skip": 3}), Fraction(1, 2), 1) == (None, "tied_votes")


def test_support_uses_all_top_candidates_and_distinguishes_zero_overlap():
    votes = Counter({"take": 5, "skip": 3})
    assert choose(votes, Fraction(1, 2), 8) == ("take", "answered")
    assert choose(votes, Fraction(1, 2), 9) == (None, "insufficient_support")
    assert choose(Counter(), Fraction(1, 2), 8) == (None, "no_overlap")
