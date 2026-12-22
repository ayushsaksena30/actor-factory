import pytest
from store import Store

def same(a, b):
    return repr(a) == repr(b)

def test_isolated_from_callers():
    doc, val = {"a": {"b": [1]}}, {"x": [1]}
    s = Store(doc)
    doc["a"]["b"].append(2)
    s.set(("v",), val); val["x"].append(2)
    s.get()["a"]["b"].append(3); s.get(("v", "x")).append(3)
    assert s.get() == {"a": {"b": [1]}, "v": {"x": [1]}}

def test_shared_objects_in_the_input_become_independent():
    shared = [1]
    s = Store({"a": shared, "b": shared})
    s.set(("a", 0), 9)
    assert s.get() == {"a": [9], "b": [1]}
    s.set(("c",), [shared, shared, {"k": shared}]); s.set(("c", 0, 0), 7)
    assert s.get(("c",)) == [[7], [1], {"k": [1]}]

def test_get_returns_no_object_twice():
    shared = {"n": []}
    out = Store([shared, shared]).get()
    out[0]["n"].append(1)
    assert out == [{"n": [1]}, {"n": []}]

def test_setting_a_value_read_from_the_store():
    s = Store({"a": [1]})
    s.set(("b",), s.get(("a",))); s.set(("a", 0), 2)
    assert s.get() == {"a": [2], "b": [1]}

def test_deep_undo_redo():
    s = Store({"a": {"b": [1]}})
    s.set(("a", "b", 0), 2); s.set(("a", "b", 1), 3)
    assert s.undo() is True and s.get() == {"a": {"b": [2]}}
    assert s.undo() is True and s.get() == {"a": {"b": [1]}} and s.undo() is False
    assert s.redo() is True and s.redo() is True and s.redo() is False and s.get() == {"a": {"b": [2, 3]}}
    s.undo(); s.set(("z",), 1)
    assert s.redo() is False

@pytest.mark.parametrize("path", [("x",), ("l", 5), ("l", -1), ("l", 0, "q"), ("s", 0), ("n", "k"), ("x", "y")])
def test_missing_paths(path):
    s = Store({"l": [1], "s": "text", "n": None})
    for call in (lambda: s.get(path), lambda: s.delete(path)):
        with pytest.raises(KeyError):
            call()
    if path != ("x",):
        with pytest.raises(KeyError):
            s.set(path, 1)
    assert s.undo() is False and s.get() == {"l": [1], "s": "text", "n": None}

def test_delete():
    s = Store({"l": [1, 2], "k": None})
    s.delete(("l", 0)); s.delete(("k",))
    assert s.get() == {"l": [2]}
    with pytest.raises(KeyError):
        s.delete(())
    s.undo(); s.undo()
    assert s.get() == {"l": [1, 2], "k": None}

def test_failed_or_empty_change_keeps_redo():
    s = Store({"a": 1})
    s.set(("a",), 2); s.undo()
    s.set(("a",), 1)
    with pytest.raises(KeyError):
        s.set(("p", "q"), 1)
    with s.transaction():
        s.set(("a",), 5); s.set(("a",), 1)
    with pytest.raises(ZeroDivisionError):
        with s.transaction():
            s.set(("a",), 5); 1 / 0
    assert s.undo() is False and s.redo() is True and s.get() == {"a": 2}

@pytest.mark.parametrize("old, new", [(1, True), (1, 1.0), (0, False), ([{"x": 1}], [{"x": True}])])
def test_type_changes_are_changes(old, new):
    s = Store({"a": old})
    s.set(("a",), new)
    assert same(s.get(("a",)), new) and s.undo() is True and same(s.get(("a",)), old)

def test_key_order_is_not_a_change():
    s = Store({"a": 1, "b": 2})
    s.set((), {"b": 2, "a": 1})
    assert s.undo() is False

def test_transaction_is_one_step():
    s = Store({"l": []})
    with s.transaction():
        s.set(("l", 0), [1]); s.set(("l", 0, 0), 2); s.set(("k",), 1)
    assert s.get() == {"l": [[2]], "k": 1} and s.undo() and s.get() == {"l": []} and s.undo() is False
    assert s.redo() and s.get() == {"l": [[2]], "k": 1}

def test_nested_transactions():
    s = Store({"a": [0]})
    with s.transaction():
        s.set(("a", 0), 1)
        with pytest.raises(ValueError):
            with s.transaction():
                s.set(("a", 0), 2); s.set(("b",), 1)
                raise ValueError
        assert s.get() == {"a": [1]}
        with s.transaction():
            s.set(("c",), 3)
    assert s.get() == {"a": [1], "c": 3} and s.undo() and s.get() == {"a": [0]} and s.undo() is False

def test_outer_rollback_after_inner_success():
    s = Store({"a": [0]})
    with pytest.raises(ValueError):
        with s.transaction():
            with s.transaction():
                s.set(("a", 0), 1)
            raise ValueError
    assert s.get() == {"a": [0]} and s.undo() is False

def test_rollback_on_base_exception():
    s = Store({"a": 0})
    with pytest.raises(KeyboardInterrupt):
        with s.transaction():
            s.set(("a",), 1)
            raise KeyboardInterrupt
    assert s.get() == {"a": 0}

def test_undo_inside_transaction():
    s = Store({"a": 0})
    s.set(("a",), 1)
    for call in (s.undo, s.redo):
        with pytest.raises(RuntimeError):
            with s.transaction():
                call()
    assert s.get() == {"a": 1} and s.undo() is True

def test_root():
    s = Store()
    assert s.get() == {}
    s.set((), None)
    assert s.get() is None and s.undo() and s.get() == {}
    assert Store([]).get() == []
