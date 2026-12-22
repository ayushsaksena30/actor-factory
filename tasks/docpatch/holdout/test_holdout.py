import copy
import pytest
from docpatch import PatchError, apply_patch

def op(o, p, *v):
    return {"op": o, "path": p, **({"value": v[0]} if v else {})}

@pytest.mark.parametrize("doc, ops, want", [
    ({"a": 1}, None, {"a": 1}), ({"a": 1}, [], {"a": 1}),
    ({}, [op("add", "/", 1)], {"": 1}),
    ({}, [op("add", "/a~1b", 1), op("add", "/m~0n", 2), op("add", "/~01", 3)], {"a/b": 1, "m~n": 2, "~1": 3}),
    ([1, 2], [op("add", "/0", 0)], [0, 1, 2]),
    ([1, 2], [op("add", "/2", 3)], [1, 2, 3]),
    ([1, 2], [op("add", "/-", 3)], [1, 2, 3]),
    ({"-": 1}, [op("replace", "/-", 2)], {"-": 2}),
    ({"0": "x"}, [op("remove", "/0")], {}),
    ({"01": 1}, [op("replace", "/01", 2)], {"01": 2}),
    ({"a": None}, [op("replace", "/a", 1)], {"a": 1}),
    ({"a": None}, [op("test", "/a", None)], {"a": None}),
    ({"a": 1}, [op("add", "", [1])], [1]),
    ({"a": 1}, [op("replace", "", None)], None),
    ({"a": 1}, [op("test", "/a", 1.0)], {"a": 1}),
    ({"a": [{"b": 1}]}, [op("add", "/a/0/c", 2), op("remove", "/a/0/b")], {"a": [{"c": 2}]}),
])
def test_ok(doc, ops, want):
    assert apply_patch(doc, ops) == want

@pytest.mark.parametrize("doc, bad", [
    ([1, 2], op("add", "/3", 0)), ([1, 2], op("add", "/-1", 0)), ([1, 2], op("add", "/01", 0)),
    ([1, 2], op("replace", "/2", 0)), ([1, 2], op("replace", "/-", 0)), ([1, 2], op("remove", "/-")),
    ([1, 2], op("remove", "/-1")), ([1, 2], op("add", "/\u0661", 0)), ([1, 2], op("add", "/ 1", 0)),
    ({}, op("replace", "/a", 1)), ({}, op("remove", "/a")), ({}, op("remove", "")),
    ({}, op("add", "/a/b", 1)), ({}, op("add", "a", 1)), ({"a": "xyz"}, op("test", "/a/0", "x")),
    ({"a": None}, op("add", "/a/b", 1)), ({}, op("add", "/a")), ({"a": 1}, op("move", "/a")),
    ({"a": None}, op("test", "/a")), ({"a": True}, op("test", "/a", 1)), ({"a": 0}, op("test", "/a", False)),
    ({"a": [{"b": 1}]}, op("test", "/a", [{"b": True}])), ({"a": [1]}, op("test", "/a", [1, 2])),
    ({}, op("test", "/a", None)),
])
def test_errors_carry_the_index_and_change_nothing(doc, bad):
    ops = [op("test", "", copy.deepcopy(doc)), bad]
    before = copy.deepcopy((doc, ops))
    with pytest.raises(PatchError) as e:
        apply_patch(doc, ops)
    assert e.value.index == 1 and (doc, ops) == before

def test_nothing_is_shared_or_modified():
    doc, value = {"keep": [1]}, {"x": []}
    ops = [op("add", "/v", value), op("add", "/v/x/-", 1), op("add", "/w", value)]
    before = copy.deepcopy((doc, ops))
    out = apply_patch(doc, ops)
    assert out == {"keep": [1], "v": {"x": [1]}, "w": {"x": []}} and (doc, ops) == before
    out["keep"].append(2); out["w"]["x"].append(9)
    assert (doc, ops) == before

def test_no_ops_still_copies():
    doc = {"a": [1]}
    out = apply_patch(doc, None)
    out["a"].append(2)
    assert doc == {"a": [1]}
