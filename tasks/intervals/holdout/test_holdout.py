import pytest
from intervals import merge_intervals as m

@pytest.mark.parametrize("given, want", [
    (None, []), ([], []), ([None], []),
    ([(1, 2), (3, 4)], [(1, 4)]),
    ([(1, 2), (4, 5)], [(1, 2), (4, 5)]),
    ([(1, 10), (2, 3), (11, 12)], [(1, 12)]),
    ([(5, 1), None, (7, 7)], [(1, 5), (7, 7)]),
    ([(-3, -1), (0, 0)], [(-3, 0)]),
    ([(None, 3), (4, 6)], [(None, 6)]),
    ([(4, None), (1, 3)], [(1, None)]),
    ([(5, None), (1, 3)], [(1, 3), (5, None)]),
    ([(5, None), (8, 9), (100, 200)], [(5, None)]),
    ([(None, 0), (None, 5), (3, 4)], [(None, 5)]),
    ([(None, None), (1, 2)], [(None, None)]),
    ([(None, -5), (0, None)], [(None, -5), (0, None)]),
    ([(0, None), (None, 0)], [(None, None)]),
    ([(2, 2), (2, 2)], [(2, 2)]),
])
def test_cases(given, want):
    got = m(given)
    assert got == want and all(type(x) is tuple for x in got)

def test_input_untouched_and_lists_accepted():
    data = [[5, 1], [3, 9]]
    assert m(data) == [(1, 9)] and data == [[5, 1], [3, 9]]

def test_generator():
    assert m(x for x in [(3, 4), (1, 2)]) == [(1, 4)]
