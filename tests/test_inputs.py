"""Input loading (docs/lld.md §5): spec sources, context files, ignore rules, caps."""

import io
import os
from pathlib import Path

import pytest

from actor_factory.inputs import (
    BINARY_SNIFF_BYTES, ContextLoader, DefaultContextLoader, InputError,
    load_context, load_task, parse_gitignore, read_spec,
)
from actor_factory.schemas import ContextBundle, RunConfig, SpecSource, TaskInput, TaskMode

CFG = RunConfig()


def write(path: Path, data: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return path


def rels(bundle: ContextBundle) -> list[str]:
    return [f.rel_path for f in bundle.files]


def reasons(bundle: ContextBundle) -> dict[str, str]:
    return dict(bundle.skipped)


class FakeTty(io.StringIO):
    def isatty(self) -> bool:
        return True


# --- spec sources -----------------------------------------------------------------

def test_inline_spec_is_stripped():
    assert read_spec(spec_inline="  Add slugify().\n") == ("Add slugify().", SpecSource.INLINE)


def test_spec_file_and_task_dir(tmp_path):
    spec = write(tmp_path / "spec.md", "# Merge\nMerge intervals.\n")
    assert read_spec(spec_file=spec) == ("# Merge\nMerge intervals.", SpecSource.FILE)
    assert read_spec(task_dir=tmp_path) == ("# Merge\nMerge intervals.", SpecSource.TASK_DIR)


def test_stdin_fallback_reads_to_eof_and_prompts_only_on_a_tty(capsys):
    assert read_spec(stdin=io.StringIO("line 1\nline 2\n")) == ("line 1\nline 2", SpecSource.STDIN)
    assert capsys.readouterr().err == ""
    read_spec(stdin=FakeTty("spec"))
    assert "Ctrl+D" in capsys.readouterr().err


@pytest.mark.parametrize("kwargs, match", [
    ({"spec_inline": "a", "spec_file": "x.md"}, "exactly one"),
    ({"spec_inline": "   "}, "empty"),
    ({"stdin": io.StringIO("")}, "empty"),
    ({"spec_file": "does/not/exist.md"}, "not found"),
])
def test_bad_spec_sources_raise(kwargs, match):
    with pytest.raises(InputError, match=match):
        read_spec(**kwargs)


def test_non_utf8_spec_file_raises(tmp_path):
    with pytest.raises(InputError, match="not UTF-8"):
        read_spec(spec_file=write(tmp_path / "s.md", b"\xff\xfe spec"))


# --- context: basics -----------------------------------------------------------------

def test_no_inputs_gives_the_empty_bundle():
    assert load_context([], CFG) == ContextBundle()


def test_directory_loading_is_sorted_and_relative(tmp_path):
    write(tmp_path / "b.py", "print('b')\n")
    write(tmp_path / "a.json", '{"a": 1}')
    write(tmp_path / "pkg" / "mod.py", "x = 1\n")
    write(tmp_path / "Makefile", "all:\n")
    bundle = load_context([tmp_path], CFG)
    assert bundle.root == tmp_path.resolve()
    assert rels(bundle) == ["Makefile", "a.json", "b.py", "pkg/mod.py"]
    assert [f.kind for f in bundle.files] == ["", "json", "py", "py"]
    assert bundle.files[2].content == "print('b')\n" and not bundle.files[2].truncated
    assert bundle.total_bytes == sum(len(f.content.encode()) for f in bundle.files)
    assert bundle.skipped == ()


def test_single_file_and_mixed_inputs_share_a_common_root(tmp_path):
    a = write(tmp_path / "proj" / "src" / "a.py", "a = 1\n")
    b = write(tmp_path / "proj" / "data" / "rows.csv", "x,y\n1,2\n")
    single = load_context([a], CFG)
    assert single.root == a.parent.resolve() and rels(single) == ["a.py"]
    both = load_context([a, b.parent, a], CFG)  # duplicate input is loaded once
    assert both.root == (tmp_path / "proj").resolve()
    assert rels(both) == ["src/a.py", "data/rows.csv"]


def test_missing_input_path_raises(tmp_path):
    with pytest.raises(InputError, match="not found"):
        load_context([tmp_path / "nope"], CFG)


def test_loader_class_satisfies_the_protocol(tmp_path):
    loader = DefaultContextLoader(stdin=io.StringIO("from stdin"))
    assert isinstance(loader, ContextLoader)
    assert loader.read_spec(None, None, None) == ("from stdin", SpecSource.STDIN)
    write(tmp_path / "x.py", "x = 1\n")
    assert rels(loader.load_context([tmp_path], CFG)) == ["x.py"]


# --- ignore rules -----------------------------------------------------------------------

def test_ignored_dirs_files_and_secrets(tmp_path):
    for d in (".git", "__pycache__", ".venv", "node_modules", "pkg.egg-info", "build"):
        write(tmp_path / d / "inner.py", "should not load\n")
    for f in (".DS_Store", "m.pyc", "logo.png", "bundle.zip", ".env", ".env.local", "server.key"):
        write(tmp_path / f, "x")
    write(tmp_path / "keep.py", "keep = True\n")
    bundle = load_context([tmp_path], CFG)
    assert rels(bundle) == ["keep.py"]
    r = reasons(bundle)
    assert r[".git/"] == r["__pycache__/"] == r[".venv/"] == r["node_modules/"] == "ignored dir"
    assert r["pkg.egg-info/"] == r["build/"] == "ignored dir"
    assert r[".DS_Store"] == r["m.pyc"] == r["logo.png"] == r["bundle.zip"] == "ignored file type"
    assert r[".env"] == r[".env.local"] == r["server.key"] == "possible secret file"
    assert not any(k.endswith("inner.py") for k in r)  # ignored dirs are not descended


def test_explicit_file_bypasses_name_rules(tmp_path):
    env = write(tmp_path / ".env.example", "API_URL=http://localhost\n")
    assert rels(load_context([env], CFG)) == [".env.example"]


def test_top_level_gitignore(tmp_path):
    write(tmp_path / ".gitignore", "# comment\n*.log\n/out/\nsecret_dir/\ndocs/*.tmp\n!keep.log\n")
    write(tmp_path / "app.py", "x = 1\n")
    write(tmp_path / "run.log", "log\n")
    write(tmp_path / "sub" / "deep.log", "log\n")
    write(tmp_path / "out" / "o.py", "o\n")
    write(tmp_path / "sub" / "out" / "kept.py", "anchored /out/ only matches at the root\n")
    write(tmp_path / "secret_dir" / "s.py", "s\n")
    write(tmp_path / "docs" / "a.tmp", "t\n")
    write(tmp_path / "keep.log", "negation is not supported: still ignored\n")
    bundle = load_context([tmp_path], CFG)
    assert rels(bundle) == [".gitignore", "app.py", "sub/out/kept.py"]
    r = reasons(bundle)
    assert {k for k, v in r.items() if v == "gitignored"} == {
        "run.log", "sub/deep.log", "out/", "secret_dir/", "docs/a.tmp", "keep.log"}


def test_parse_gitignore_dir_only_patterns():
    match = parse_gitignore(["cache/", "/top.txt"])
    assert match("cache", True) and not match("cache", False)
    assert match("top.txt", False) and not match("sub/top.txt", False)


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks unavailable")
def test_symlinks_are_not_followed(tmp_path):
    target = write(tmp_path / "outside" / "real.py", "r\n")
    proj = tmp_path / "proj"
    write(proj / "a.py", "a\n")
    (proj / "link.py").symlink_to(target)
    (proj / "linkdir").symlink_to(target.parent, target_is_directory=True)
    bundle = load_context([proj], CFG)
    assert rels(bundle) == ["a.py"]
    assert reasons(bundle) == {"link.py": "symlink not followed", "linkdir/": "symlink not followed"}


# --- binary / encoding ------------------------------------------------------------------

def test_binary_and_non_utf8_are_listed_without_content(tmp_path):
    write(tmp_path / "data.bin", b"abc\x00def")
    write(tmp_path / "late_nul.dat", b"a" * BINARY_SNIFF_BYTES + b"\x00")  # NUL after the sniff window
    write(tmp_path / "latin1.txt", "café".encode("latin-1"))
    bundle = load_context([tmp_path], CFG)
    by = {f.rel_path: f for f in bundle.files}
    assert by["data.bin"].content is None and by["data.bin"].size_bytes == 7 and by["data.bin"].kind == "bin"
    assert by["latin1.txt"].content is None
    assert by["late_nul.dat"].content is not None  # LLD rule: only the first 8 KB is sniffed
    r = reasons(bundle)
    assert r["data.bin"] == "binary: content not loaded"
    assert r["latin1.txt"] == "not UTF-8: content not loaded"
    assert bundle.total_bytes == len(by["late_nul.dat"].content.encode())


# --- caps -----------------------------------------------------------------------------------

def test_max_files_stops_loading_and_records_one_entry(tmp_path):
    for name in "abcde":
        write(tmp_path / f"{name}.py", f"{name} = 1\n")
    bundle = load_context([tmp_path], RunConfig(max_files=2))
    assert rels(bundle) == ["a.py", "b.py"]
    assert len(bundle.skipped) == 1
    assert bundle.skipped[0][0] == "c.py" and "max_files=2" in bundle.skipped[0][1]


def test_max_file_bytes_keeps_head_and_tail_lines(tmp_path):
    lines = [f"line {i:04d}\n" for i in range(1000)]
    big = write(tmp_path / "big.log", "".join(lines))
    cap = 1000
    f = load_context([big], RunConfig(max_file_bytes=cap)).files[0]
    assert f.truncated and f.size_bytes == big.stat().st_size
    assert len(f.content.encode()) <= cap
    assert f.content.startswith("line 0000\n") and f.content.endswith("line 0999\n")
    head, marker, tail = f.content.partition("\n... [truncated ")
    assert marker and all(l in lines for l in head.splitlines(keepends=True)[:-1])
    omitted = int(tail.split(" bytes]")[0])
    assert omitted == f.size_bytes - len(head.encode()) - len(tail.split("...\n", 1)[1].encode())


@pytest.mark.parametrize("text", ["x" * 5000, "é" * 3000, "日本語" * 1000])
def test_truncation_without_newlines_stays_valid_and_within_cap(tmp_path, text):
    path = write(tmp_path / "one_line.txt", text)
    f = load_context([path], RunConfig(max_file_bytes=500)).files[0]
    assert f.truncated and f.content is not None
    assert len(f.content.encode("utf-8")) <= 500
    assert f.content[0] == text[0] and f.content[-1] == text[-1]


def test_max_total_bytes_skips_files_that_do_not_fit(tmp_path):
    write(tmp_path / "a.txt", "a" * 40)
    write(tmp_path / "b.txt", "b" * 40)
    write(tmp_path / "c.txt", "c" * 40)
    write(tmp_path / "d.txt", "d" * 10)
    bundle = load_context([tmp_path], RunConfig(max_file_bytes=50, max_total_bytes=100))
    assert rels(bundle) == ["a.txt", "b.txt", "d.txt"]  # d still fits after c is skipped
    assert bundle.total_bytes == 90
    assert "max_total_bytes=100" in reasons(bundle)["c.txt"]


# --- whole task ------------------------------------------------------------------------------

def test_minimal_inline_task_has_empty_optional_inputs():
    task = load_task(spec_inline="Add a slugify() helper.")
    assert task.spec_source is SpecSource.INLINE
    assert task.task_id.startswith("inline-") and len(task.task_id) == len("inline-") + 8
    assert task.context == ContextBundle()
    assert task.interface_code is None and task.holdout_tests is None and task.mode is None
    assert task.config == RunConfig()
    assert load_task(spec_inline="Add a slugify() helper.").task_id == task.task_id  # deterministic


def make_task_dir(tmp_path: Path) -> Path:
    tdir = tmp_path / "tasks" / "merge_intervals"
    write(tdir / "spec.md", "Merge overlapping intervals.\n")
    write(tdir / "interface.py", "def merge(xs): ...\n")
    write(tdir / "inputs" / "solution" / "merge.py", "def merge(xs):\n    return xs\n")
    write(tdir / "holdout" / "test_holdout.py", "def test_hidden(): ...\n")
    write(tdir / "reference" / "merge.py", "# reference solution\n")
    return tdir


def test_task_dir_picks_up_interface_inputs_and_holdout(tmp_path):
    tdir = make_task_dir(tmp_path)
    task = load_task(task_dir=tdir, mode=TaskMode.REPAIR)
    assert task.task_id == "merge_intervals" and task.spec_source is SpecSource.TASK_DIR
    assert task.interface_code == "def merge(xs): ...\n"
    assert task.holdout_tests == "def test_hidden(): ...\n"
    assert task.mode is TaskMode.REPAIR
    assert task.context.root == (tdir / "inputs").resolve()
    assert rels(task.context) == ["solution/merge.py"]


def test_holdout_and_reference_never_reach_the_context(tmp_path):
    tdir = make_task_dir(tmp_path)
    task = load_task(task_dir=tdir, inputs=[tdir])  # whole task dir passed as an input
    loaded = rels(task.context)
    assert not any(p.startswith(("holdout/", "reference/")) for p in loaded)
    assert reasons(task.context)["holdout/"] == reasons(task.context)["reference/"] == "hidden from agents"
    other = write(tmp_path / "elsewhere" / "hidden_tests.py", "def test_h(): ...\n")
    t2 = load_task(spec_inline="spec", holdout_file=other, inputs=[other.parent])
    assert t2.holdout_tests and rels(t2.context) == []
    assert reasons(t2.context) == {"hidden_tests.py": "hidden from agents"}


def test_explicit_flag_conflicting_with_task_dir_file_raises(tmp_path):
    tdir = make_task_dir(tmp_path)
    with pytest.raises(InputError, match="--interface"):
        load_task(task_dir=tdir, interface_file=tdir / "interface.py")


def test_spec_file_task_with_optional_files(tmp_path):
    spec = write(tmp_path / "add_feature.md", "Add a feature.")
    iface = write(tmp_path / "iface.py", "def f(): ...\n")
    task = load_task(spec_file=spec, interface_file=iface)
    assert task.task_id == "add_feature" and task.interface_code == "def f(): ...\n"
    with pytest.raises(InputError, match="interface file not found"):
        load_task(spec_file=spec, interface_file=tmp_path / "missing.py")


# --- JSON compatibility ------------------------------------------------------------------------

def test_loaded_task_round_trips_through_json(tmp_path):
    tdir = make_task_dir(tmp_path)
    write(tdir / "inputs" / "blob.bin", b"\x00\x01\x02")
    write(tdir / "inputs" / "big.log", "".join(f"row {i}\n" for i in range(5000)))
    write(tdir / "inputs" / "node_modules" / "x.js", "x")
    task = load_task(task_dir=tdir, config=RunConfig(max_file_bytes=2000))
    by = {f.rel_path: f for f in task.context.files}
    assert by["blob.bin"].content is None and by["big.log"].truncated
    assert task.context.skipped  # binary + ignored dir recorded
    text = task.to_json()
    assert TaskInput.from_json(text) == task
    assert ContextBundle.from_json(task.context.to_json()) == task.context


@pytest.mark.parametrize("name", [
    "credentials.json", "secrets.yaml", "secrets.yml", ".npmrc", ".pypirc", "service-account.json",
    "id_ecdsa", "id_ecdsa.pub", "prod.env", "Credentials.JSON", "PROD.ENV", "gcp-credentials.json",
])
def test_more_secret_file_names_are_skipped(name) -> None:
    from actor_factory.inputs.ignore import file_ignore_reason

    assert file_ignore_reason(name) == "possible secret file"


@pytest.mark.parametrize("name", ["environment.py", "service.py", "keys.py", "config.json", "secret_santa.py"])
def test_ordinary_files_are_not_mistaken_for_secrets(name) -> None:
    from actor_factory.inputs.ignore import file_ignore_reason

    assert file_ignore_reason(name) is None
