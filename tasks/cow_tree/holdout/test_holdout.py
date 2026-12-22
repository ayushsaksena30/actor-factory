import time

import pytest
from cowtree import Tree


def base():
    return {
        "db": {"host": "a", "opts": {"pool": 5, "tags": ["x"]}},
        "debug": True,
        "svc": {"url": "u", "retries": 3},
    }


class Boom(Exception):
    pass


# --- Isolation and aliasing ------------------------------------------------------

def test_child_changes_never_reach_parent_or_sibling():
    root = Tree(base())
    c1, c2 = root.child(), root.child()
    c1.set(("db", "opts", "pool"), 9)
    c1.set(("db", "host"), "b")
    c1.delete(("svc", "retries"))
    assert root.to_dict() == base()
    assert c2.to_dict() == base()
    assert c1.get(("db",)) == {"host": "b", "opts": {"pool": 9, "tags": ["x"]}}
    assert c1.get(("svc",)) == {"url": "u"}


def test_returned_values_are_copies_at_every_level():
    root = Tree(base())
    mid = root.child()
    leaf = mid.child()
    leaf.get(("db", "opts", "tags")).append("y")
    leaf.get(("db",))["host"] = "zzz"
    leaf.to_dict()["db"]["opts"]["pool"] = 0
    mid.get(("db", "opts"))["tags"].append("y")
    root.get(("db", "opts", "tags")).append("y")
    root.to_dict()["svc"]["url"] = "changed"
    assert root.to_dict() == base() and mid.to_dict() == base() and leaf.to_dict() == base()


def test_values_passed_in_are_copied():
    data = base()
    root = Tree(data)
    data["db"]["opts"]["tags"].append("y")
    data["new"] = 1
    child = root.child()
    value = {"list": [1, 2], "inner": {"k": "v"}}
    child.set(("x",), value)
    child.set(("y",), value)
    value["list"].append(3)
    value["inner"]["k"] = "changed"
    assert child.get(("x",)) == {"list": [1, 2], "inner": {"k": "v"}}
    child.set(("x", "inner", "k"), "only-x")
    assert child.get(("y", "inner")) == {"k": "v"}
    assert root.to_dict() == base()
    root.set(("shared",), value)
    value["list"].clear()
    assert root.get(("shared", "list")) == [1, 2, 3]


def test_validate_gets_a_copy():
    def meddle(view):
        view["db"]["opts"]["tags"].append("from-validate")
        view["extra"] = 1

    root = Tree(base(), validate=meddle)
    root.set(("debug",), False)
    expected = base()
    expected["debug"] = False
    assert root.to_dict() == expected


# --- Views ----------------------------------------------------------------------------

def test_overlay_sees_later_parent_changes_unless_covered():
    root = Tree(base())
    child = root.child()
    root.set(("new",), 1)
    assert child.get(("new",)) == 1
    child.set(("db", "host"), "mine")
    root.set(("db", "port"), 5432)
    root.set(("db", "host"), "theirs")
    assert child.get(("db",)) == {"host": "mine", "port": 5432, "opts": {"pool": 5, "tags": ["x"]}}
    assert root.get(("db", "host")) == "theirs"


def test_setting_a_dict_hides_the_parents_keys_even_later_ones():
    root = Tree(base())
    child = root.child()
    child.set(("svc",), {"url": "v"})
    root.set(("svc", "timeout"), 30)
    assert child.get(("svc",)) == {"url": "v"}
    assert root.get(("svc",)) == {"url": "u", "retries": 3, "timeout": 30}


def test_tombstones_shadow_across_three_levels():
    root = Tree(base())
    l1 = root.child()
    l2 = l1.child()
    l3 = l2.child()

    l1.delete(("debug",))
    for t in (l1, l2, l3):
        with pytest.raises(KeyError):
            t.get(("debug",))
    assert root.get(("debug",)) is True
    root.set(("debug",), False)
    assert "debug" not in l3.to_dict()

    l2.delete(("svc", "retries"))
    assert l2.get(("svc",)) == l3.get(("svc",)) == {"url": "u"}
    assert l1.get(("svc",)) == root.get(("svc",)) == {"url": "u", "retries": 3}

    l3.set(("svc", "retries"), 7)
    assert l3.get(("svc", "retries")) == 7
    with pytest.raises(KeyError):
        l2.get(("svc", "retries"))

    l2.set(("debug",), {"level": 1})
    assert l2.get(("debug",)) == l3.get(("debug",)) == {"level": 1}
    with pytest.raises(KeyError):
        l1.get(("debug",))
    assert root.get(("debug",)) is False


def test_setting_a_deleted_path_again_starts_empty():
    root = Tree(base())
    l1 = root.child()
    l2 = l1.child()
    l1.delete(("svc",))
    l1.set(("svc",), {"url": "v"})
    root.set(("svc", "timeout"), 1)
    assert l1.get(("svc",)) == {"url": "v"}
    assert l2.get(("svc",)) == {"url": "v"}
    assert root.get(("svc",)) == {"url": "u", "retries": 3, "timeout": 1}


def test_changes_inside_a_dict_the_parent_no_longer_has_are_skipped():
    root = Tree(base())
    child = root.child()
    child.set(("svc", "retries"), 9)
    child.delete(("db", "host"))
    root.delete(("svc",))
    root.delete(("db",))
    assert child.to_dict() == {"debug": True}
    root.set(("svc",), {"url": "w"})
    assert child.get(("svc",)) == {"url": "w", "retries": 9}


@pytest.mark.parametrize("path", [("nope",), ("db", "nope"), ("db", "host", "x"), ("db", "opts", "tags", "0")])
def test_missing_paths_raise_key_error(path):
    root = Tree(base())
    child = root.child()
    for t in (root, child):
        with pytest.raises(KeyError):
            t.get(path)
        with pytest.raises(KeyError):
            t.delete(path)
    assert root.to_dict() == base() and child.to_dict() == base()


@pytest.mark.parametrize("path", [("nope", "x"), ("db", "host", "x"), ("db", "opts", "tags", "0")])
def test_set_needs_dicts_on_the_way(path):
    root = Tree(base())
    child = root.child()
    for t in (root, child):
        with pytest.raises(KeyError):
            t.set(path, 1)
    assert root.to_dict() == base() and child.to_dict() == base()


def test_child_does_not_copy_data():
    root = Tree({f"k{i}": i for i in range(200_000)})
    start = time.perf_counter()
    kids = [root.child() for _ in range(500)]
    assert time.perf_counter() - start < 1.0
    assert kids[-1].get(("k199999",)) == 199_999


# --- Commit --------------------------------------------------------------------------

def test_commit_applies_changes_in_order_and_clears_the_overlay():
    root = Tree(base())
    child, sibling = root.child(), root.child()
    child.set(("db", "host"), "b")
    child.delete(("svc", "retries"))
    child.set(("svc", "retries"), 1)
    child.delete(("debug",))
    child.set(("svc",), {"url": "v"})
    before = child.to_dict()
    child.commit()
    assert child.to_dict() == before == root.to_dict()
    assert root.get(("svc",)) == {"url": "v"} and "debug" not in root.to_dict()
    assert sibling.to_dict() == root.to_dict()
    root.set(("db", "host"), "c")
    assert child.get(("db", "host")) == "c"  # no changes of its own any more
    child.commit()
    assert root.get(("db", "host")) == "c"


def test_commit_across_three_levels():
    root = Tree(base())
    l1 = root.child()
    l2 = l1.child()
    l3 = l2.child()
    l3.set(("db", "opts", "pool"), 50)
    l3.delete(("debug",))
    l3.commit()
    assert l2.get(("db", "opts", "pool")) == 50 and root.get(("db", "opts", "pool")) == 5
    l2.commit()
    assert l1.to_dict() == l3.to_dict() and "debug" in root.to_dict()
    l1.commit()
    assert root.get(("db", "opts", "pool")) == 50 and "debug" not in root.to_dict()
    assert l3.to_dict() == root.to_dict()


def test_commit_errors():
    root = Tree(base())
    with pytest.raises(RuntimeError):
        root.commit()
    child = root.child()
    with child.transaction():
        child.set(("debug",), False)
        with pytest.raises(RuntimeError):
            child.commit()
    assert root.get(("debug",)) is True
    child.commit()
    assert root.get(("debug",)) is False


# --- Validation --------------------------------------------------------------------

def test_commit_is_validated_once_on_its_final_result():
    calls = []

    def same_a_and_b(view):
        calls.append(view)
        if view["a"] != view["b"]:
            raise ValueError("a and b differ")

    root = Tree({"a": 1, "b": 1}, validate=same_a_and_b)
    child = root.child()
    child.set(("a",), 2)
    child.set(("b",), 2)
    calls.clear()
    child.commit()
    assert len(calls) == 1
    assert root.to_dict() == {"a": 2, "b": 2}


def test_failed_change_on_the_root_is_undone():
    def small_b(view):
        if view.get("b", 0) > 5:
            raise ValueError("b too big")

    root = Tree({"a": 1, "b": 1}, validate=small_b)
    with pytest.raises(ValueError):
        root.set(("b",), 9)
    assert root.to_dict() == {"a": 1, "b": 1}


def test_failed_commit_changes_nothing_and_keeps_the_overlay():
    def small_b(view):
        if view["cfg"]["b"] > 5:
            raise ValueError("b too big")

    root = Tree({"cfg": {"a": 1, "b": 1}, "x": [1]}, validate=small_b)
    child = root.child()
    child.set(("cfg", "a"), 2)
    child.delete(("x",))
    child.set(("cfg", "b"), 9)
    view = child.to_dict()
    with pytest.raises(ValueError):
        child.commit()
    assert root.to_dict() == {"cfg": {"a": 1, "b": 1}, "x": [1]}
    assert child.to_dict() == view
    child.set(("cfg", "b"), 3)
    child.commit()
    assert root.to_dict() == {"cfg": {"a": 2, "b": 3}}


def test_failed_commit_from_a_deep_overlay():
    def no_beta(view):
        if "beta" in view:
            raise ValueError("beta is not allowed")

    root = Tree({"a": 1}, validate=no_beta)
    l1 = root.child()
    l2 = l1.child()
    l2.set(("beta",), True)
    l2.set(("a",), 2)
    l2.commit()
    assert l1.to_dict() == {"a": 2, "beta": True}
    with pytest.raises(ValueError):
        l1.commit()
    assert root.to_dict() == {"a": 1}
    assert l1.to_dict() == {"a": 2, "beta": True}
    l1.delete(("beta",))
    l1.commit()
    assert root.to_dict() == {"a": 2}


# --- Transactions ------------------------------------------------------------------

def test_nested_transactions_on_an_overlay():
    root = Tree(base())
    child = root.child()
    with child.transaction():
        child.set(("debug",), False)
        with pytest.raises(Boom):
            with child.transaction():
                child.set(("db", "host"), "inner")
                child.delete(("svc",))
                raise Boom
        assert child.get(("db", "host")) == "a" and child.get(("svc", "url")) == "u"
        with child.transaction():
            child.set(("db", "port"), 1)
    assert child.get(("debug",)) is False and child.get(("db", "port")) == 1
    with pytest.raises(Boom):
        with child.transaction():
            child.set(("debug",), "x")
            child.delete(("db",))
            raise Boom
    assert child.get(("debug",)) is False and child.get(("db", "port")) == 1
    assert root.to_dict() == base()


def test_root_transaction_validates_only_at_the_end():
    calls = []

    def same_a_and_b(view):
        calls.append(dict(view))
        if view["a"] != view["b"]:
            raise ValueError("a and b differ")

    root = Tree({"a": 1, "b": 1}, validate=same_a_and_b)
    with root.transaction():
        root.set(("a",), 2)
        with root.transaction():
            root.set(("b",), 2)
    assert calls == [{"a": 2, "b": 2}]
    with pytest.raises(ValueError):
        with root.transaction():
            root.set(("a",), 3)
            with root.transaction():
                root.set(("b",), 4)
    assert root.to_dict() == {"a": 2, "b": 2}


def test_rolling_back_the_parent_undoes_a_commit():
    root = Tree(base())
    child = root.child()
    child.set(("db", "host"), "b")
    with pytest.raises(Boom):
        with root.transaction():
            root.set(("debug",), False)
            child.commit()
            assert root.get(("db", "host")) == "b"
            raise Boom
    assert root.to_dict() == base()
    assert child.to_dict() == base()  # the overlay doesn't get its change back
