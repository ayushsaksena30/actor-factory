import pytest
from leaderboard import leaderboard as lb

E = [("dan", 5), ("Cy", 9), ("bob", 9), ("al", 10), ("eve", None)]

def test_ranks_ties_and_unfinished():
    assert lb(E) == [(1, "al", 10), (2, "bob", 9), (2, "Cy", 9), (4, "dan", 5), (None, "eve", None)]

@pytest.mark.parametrize("top, n", [(0, 0), (1, 1), (2, 3), (3, 3), (4, 4), (99, 4)])
def test_top_is_a_rank(top, n):
    assert lb(E, top) == lb(E)[:n]

def test_top_tie_for_first():
    assert lb([("b", 1), ("a", 1), ("c", 0)], 1) == [(1, "a", 1), (1, "b", 1)]

def test_negative_top():
    for entries in ([], E):
        with pytest.raises(ValueError):
            lb(entries, -1)

def test_lower_is_better_with_zero_none_and_negative():
    e = [("a", 3), ("a", None), ("b", 0), ("c", None), ("d", -1), ("b", 7)]
    assert lb(e, lower_is_better=True) == [(1, "d", -1), (2, "b", 0), (3, "a", 3), (None, "c", None)]
    assert lb(e) == [(1, "b", 7), (2, "a", 3), (3, "d", -1), (None, "c", None)]

def test_best_of_several_with_none_first_and_zero():
    assert lb([("a", None), ("a", 0), ("a", -2)]) == [(1, "a", 0)]
    assert lb([("a", 0), ("a", None)]) == [(1, "a", 0)]

def test_case():
    assert lb([("ann", 1), ("Bob", 1), ("Ann", 1)]) == [(1, "Ann", 1), (1, "ann", 1), (1, "Bob", 1)]
    assert lb([("b", None), ("A", None), ("a", None)]) == [(None, "A", None), (None, "a", None), (None, "b", None)]

def test_repeated_entries_do_not_skip_ranks():
    assert lb([("a", 9), ("a", 9), ("b", 5)]) == [(1, "a", 9), (2, "b", 5)]

def test_int_float_tie():
    assert [r for r, *_ in lb([("a", 1), ("b", 1.0), ("c", 0.5)])] == [1, 1, 3]

def test_generator_and_empty():
    assert lb(x for x in [("a", 1)]) == [(1, "a", 1)] and lb([]) == [] and lb([("a", None)], 3) == []
