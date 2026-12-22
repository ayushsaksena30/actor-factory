import copy
import pytest
from rules import decide, visible

T, F, N = True, False, None

def r(path, allow="off", final=None):
    d = {"path": path}
    if allow != "off":
        d["allow"] = allow
    if final is not None:
        d["final"] = final
    return d

@pytest.mark.parametrize("pattern, path, hit", [
    ("a/b", "a/b", 1), ("a/b", "a/b/c", 0), ("a/*", "a/b", 1), ("a/*", "a", 0), ("a/*", "a/b/c", 0),
    ("a/**", "a", 1), ("a/**", "a/b/c", 1), ("a/**", "ab", 0), ("**", "", 1), ("**", "x/y", 1), ("", "", 1),
    ("", "a", 0), ("*", "", 0), ("A", "a", 0), ("a*", "ab", 0), ("a*", "a*", 1), ("*/**", "", 0), ("*/**", "a", 1),
    ("a.c", "abc", 0), ("[ab]", "a", 0),
])
def test_patterns(pattern, path, hit):
    assert decide([[r(pattern, T)]], path) is (T if hit else N)

@pytest.mark.parametrize("winner, loser, path", [
    ("a/b", "a/*", "a/b"), ("a/*", "a/**", "a/b"), ("a/*", "*/b", "a/b"), ("a/**", "*/b/c", "a/b/c"),
    ("a", "a/**", "a"), ("", "**", ""), ("*/b/**", "*/*/c", "a/b/c"), ("a/*/**", "a/**", "a/b"), ("a/*", "a/*/**", "a/b"),
])
def test_specificity(winner, loser, path):
    for w, l in ((T, F), (F, T)):
        for layer in ([r(winner, w), r(loser, l)], [r(loser, l), r(winner, w)]):
            assert decide([layer], path) is w

def test_same_pattern():
    assert decide([[r("a", T), r("a", F), r("a", N)]], "a") is F
    assert decide([[r("a", N), r("a", T)]], "a") is T

def test_none_passes_on_to_the_next_layer_only():
    assert decide([[r("a/b", N), r("a/*", T)], [r("**", F)]], "a/b") is F
    assert decide([[r("a/b", N), r("a/*", T)]], "a/b") is N

def test_missing_allow_is_off():
    assert decide([[r("a/b"), r("a/*", T)], [r("**", F)]], "a/b") is T
    assert decide([[r("a", final=T)], [r("a", T)]], "a") is T
    assert decide([[r("a", T)], [r("a", final=T)]], "a") is T

def test_importance_beats_specificity_across_layers():
    assert decide([[r("**", T)], [r("a/b", F)]], "a/b") is T

def test_final():
    assert decide([[r("a", T)], [r("a", F, T)]], "a") is F
    assert decide([[r("a", T, T)], [r("a", F, T)], [r("a", T)]], "a") is F
    assert decide([[r("a", T, T)], [r("a", F, F)]], "a") is T
    assert decide([[r("a", T)], [r("a", N, T)], [r("a", F)]], "a") is N

def test_only_winners_can_be_final():
    assert decide([[r("a", T)], [r("a", F), r("**", F, T)]], "a") is T
    assert decide([[r("a", T)], [r("a", F), r("a", T, T)]], "a") is T
    assert decide([[r("a", T)], [r("a", F), r("a", F, T)]], "a") is F
    assert decide([[r("a", T)], [r("a", F, T), r("a", F)]], "a") is F

@pytest.mark.parametrize("bad", ["**/a", "a/**/b", "**/**"])
def test_bad_patterns_always_raise(bad):
    for layers in ([[r("x", T)], [r(bad, T)]], [[r(bad)]], [[r("a", F, T), r(bad, N)]]):
        with pytest.raises(ValueError):
            decide(layers, "a")

def test_nothing_applies():
    assert decide([], "a") is N and decide([[], []], "a") is N

def test_visible_ancestors():
    layers = [[r("a", F), r("a/b", T), r("c/d", T), r("e/**", T), r("e/x", F), r("e/x/y", T)]]
    assert visible(layers, ["a", "a/b", "c", "c/d", "e", "e/x/y", "e/z", "q"]) == ["c/d", "e", "e/z"]
    assert visible(layers, ["a", "a/b", "c", "c/d", "e", "e/x/y", "e/z", "q"], True) == ["c", "c/d", "e", "e/z", "q"]

def test_visible_root():
    assert visible([[r("", F), r("a", T)]], ["a", ""], True) == []
    assert visible([[r("", T)]], ["", "a"]) == [""] and visible([], ["", "a"], True) == ["", "a"]

def test_visible_order_duplicates_and_input_untouched():
    layers = [[r("**", T)]]
    before = copy.deepcopy(layers)
    assert visible(layers, ["b", "a", "b"]) == ["b", "a", "b"] and layers == before

def test_visible_final_none():
    layers = [[r("a", F), r("a/b", T)], [r("a", N, T)]]
    assert visible(layers, ["a", "a/b"]) == ["a/b"] and visible(layers, ["a"], True) == ["a"]
