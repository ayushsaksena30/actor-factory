"""Workspace staging and the pytest sandbox (docs/lld.md §4.2, §5 "Isolation of inputs")."""

import hashlib
from pathlib import Path

import pytest

from actor_factory.inputs import load_task
from actor_factory.sandbox import (
    DEFAULT_TEST_PATH, WORKSPACE_MARKER, PytestSandboxRunner, SandboxRunner,
    WorkspaceError, apply_patch, cleanup_workspace, clone_workspace, minimal_env,
    stage_workspace, temporary_workspace, trim_output, write_file,
)
from actor_factory.schemas import (
    FileChange, InterfaceContract, PatchArtifact, RunConfig, SpecSource, StagedWorkspace,
    TaskInput, TestRunResult, TestSuiteArtifact,
)


def write(path: Path, data: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return path


def snapshot(root: Path) -> dict[str, tuple[str, int]]:
    """rel path -> (sha256, mtime_ns) for every file under `root`."""
    return {
        p.relative_to(root).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def patch(*changes: tuple[str, str | None], round_num: int = 1) -> PatchArtifact:
    return PatchArtifact(
        round_num=round_num,
        changes=tuple(FileChange(path=p, new_content=c) for p, c in changes),
        rationale="test patch",
        ast_sha256="0" * 64,
    )


EMPTY_PATCH = patch()

FEATURE_TASK = TaskInput(task_id="feature", spec_text="Add add().", spec_source=SpecSource.INLINE)

ADD_IMPL = "def add(a, b):\n    return a + b\n"
ADD_TESTS = (
    "from calc import add\n\n"
    "def test_small():\n    assert add(1, 2) == 3\n\n"
    "def test_negative():\n    assert add(-1, -2) == -3\n"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    write(root / "calc.py", "def add(a, b):\n    return a - b  # bug\n")
    write(root / "data" / "blob.bin", b"\x00\x01\x02binary")
    write(root / "notes.md", "keep me\n")
    return root


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    d = tmp_path / "scratch"
    d.mkdir()
    return d


@pytest.fixture
def runner(scratch: Path) -> PytestSandboxRunner:
    return PytestSandboxRunner(RunConfig(sandbox_timeout_s=30.0), scratch_dir=scratch)


# --- staging -------------------------------------------------------------------


def test_stage_copies_context_and_never_mutates_originals(project: Path, scratch: Path) -> None:
    task = load_task(spec_inline="Fix add().", inputs=[project])
    before = snapshot(project)

    ws = stage_workspace(task, parent_dir=scratch)
    assert ws.root.parent == scratch.resolve() and ws.source_root == project.resolve()
    assert ws.files == ("calc.py", "data/blob.bin", "notes.md")
    assert (ws.root / "data" / "blob.bin").read_bytes() == b"\x00\x01\x02binary"  # copied byte-exact

    ws = apply_patch(ws, patch(("calc.py", ADD_IMPL), ("notes.md", None), ("new/mod.py", "X = 1\n")))
    assert ws.files == ("calc.py", "data/blob.bin", "new/mod.py")
    assert (ws.root / "calc.py").read_text() == ADD_IMPL

    assert snapshot(project) == before  # content and mtimes untouched
    cleanup_workspace(ws)
    assert not ws.root.exists()


def test_truncated_files_are_staged_from_the_original_bytes(tmp_path: Path, scratch: Path) -> None:
    big = "".join(f"line {i}\n" for i in range(500))
    write(tmp_path / "p" / "big.log", big)
    task = load_task(spec_inline="x", inputs=[tmp_path / "p"],
                     config=RunConfig(max_file_bytes=200))
    assert task.context.files[0].truncated
    with temporary_workspace(task, parent_dir=scratch) as ws:
        assert (ws.root / "big.log").read_text() == big


def test_stage_with_patch_and_tests_and_context_manager_cleanup(scratch: Path) -> None:
    tests = TestSuiteArtifact(test_path=DEFAULT_TEST_PATH, test_code=ADD_TESTS, rationale="r")
    with temporary_workspace(FEATURE_TASK, patch=patch(("calc.py", ADD_IMPL)),
                             tests=tests, parent_dir=scratch) as ws:
        assert ws.source_root is None
        assert ws.files == ("calc.py", DEFAULT_TEST_PATH)
        assert (ws.root / WORKSPACE_MARKER).is_file()  # marker exists but isn't listed
        root = ws.root
    assert not root.exists()
    assert list(scratch.iterdir()) == []


def test_holdout_and_interface_are_never_staged(tmp_path: Path, scratch: Path) -> None:
    task_dir = tmp_path / "tasks" / "t1"
    write(task_dir / "spec.md", "Do it.")
    write(task_dir / "interface.py", "def f(): ...\n")
    write(task_dir / "inputs" / "a.py", "A = 1\n")
    write(task_dir / "holdout" / "test_holdout.py", "def test_secret(): pass\n")
    task = load_task(task_dir=task_dir)
    assert task.holdout_tests and task.interface_code
    with temporary_workspace(task, parent_dir=scratch) as ws:
        assert ws.files == ("a.py",)


@pytest.mark.parametrize("bad", ["../escape.py", "/abs.py", "a/../../x.py", "", ".",
                                 "a\\b.py", WORKSPACE_MARKER])
def test_unsafe_patch_paths_are_rejected_and_nothing_leaks(scratch: Path, bad: str) -> None:
    with pytest.raises(WorkspaceError, match="unsafe workspace path"):
        stage_workspace(FEATURE_TASK, patch=patch(("ok.py", "1"), (bad, "x")), parent_dir=scratch)
    assert list(scratch.iterdir()) == []                  # partial workspace removed
    assert not (scratch.parent / "escape.py").exists()


def test_patch_paths_are_all_checked_before_any_write(scratch: Path) -> None:
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        with pytest.raises(WorkspaceError):
            apply_patch(ws, patch(("first.py", "1"), ("../bad.py", "2")))
        assert not (ws.root / "first.py").exists()


def test_clone_is_independent_and_cleanup_is_guarded(scratch: Path, tmp_path: Path) -> None:
    ws = stage_workspace(FEATURE_TASK, patch=patch(("a.py", "A = 1\n")), parent_dir=scratch)
    clone = write_file(clone_workspace(ws, parent_dir=scratch), "a.py", "A = 2\n")
    assert clone.root != ws.root and clone.files == ws.files
    assert (ws.root / "a.py").read_text() == "A = 1\n"

    cleanup_workspace(clone)
    cleanup_workspace(clone)                               # idempotent
    user_dir = write(tmp_path / "user" / "important.txt", "data").parent
    with pytest.raises(WorkspaceError, match="not a staged workspace"):
        cleanup_workspace(user_dir)
    assert (user_dir / "important.txt").exists()
    cleanup_workspace(ws)


def test_staged_workspace_round_trips_through_json(scratch: Path) -> None:
    with temporary_workspace(FEATURE_TASK, patch=patch(("a.py", "")), parent_dir=scratch) as ws:
        assert StagedWorkspace.from_json(ws.to_json()) == ws


# --- collection ------------------------------------------------------------------


def test_runner_is_a_sandbox_runner() -> None:
    assert isinstance(PytestSandboxRunner(), SandboxRunner)


def test_collection_accepts_valid_tests_against_the_interface_stub(scratch: Path) -> None:
    contract = InterfaceContract(
        module_path="solution/merge.py",
        source='def merge(xs):\n    """Merge overlapping intervals."""\n',
        provided=True,
    )
    code = "from solution.merge import merge\n\ndef test_a():\n    pass\n\ndef test_b():\n    pass\n"
    with_stub = PytestSandboxRunner(interface=contract, scratch_dir=scratch)
    result = with_stub.collect(code)
    assert result.ok and result.collected == 2 and result.exit_code == 0
    assert with_stub.validate_collection(code)

    without_stub = PytestSandboxRunner(scratch_dir=scratch)
    assert not without_stub.validate_collection(code)   # ImportError at collection
    assert list(scratch.iterdir()) == []                 # scratch dirs cleaned up


@pytest.mark.parametrize("code", [
    "def test_broken(:\n    pass\n",                     # syntax error
    "def helper():\n    return 1\n",                     # no tests
    "",                                                  # empty file
])
def test_collection_rejects_broken_or_empty_suites(runner: PytestSandboxRunner, code: str) -> None:
    result = runner.collect(code)
    assert not result.ok and result.collected == 0 and result.exit_code != 0


def test_collection_sees_the_staged_repo_code(project: Path, scratch: Path) -> None:
    task = load_task(spec_inline="Fix add().", inputs=[project])
    with temporary_workspace(task, parent_dir=scratch) as ws:
        r = PytestSandboxRunner(workspace=ws, scratch_dir=scratch)
        assert r.validate_collection(ADD_TESTS)


# --- execution -------------------------------------------------------------------


def test_green_run(runner: PytestSandboxRunner, scratch: Path) -> None:
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        result = runner.execute(ws, patch(("calc.py", ADD_IMPL)), ADD_TESTS)
        assert ws.files == ()                         # staged copy not modified
    assert result.green and result.exit_code == 0
    assert (result.passed, result.failed, result.errors) == (2, 0, 0)
    assert not result.timed_out and result.duration_s > 0
    assert "2 passed" in result.trimmed_traceback
    assert TestRunResult.from_json(result.to_json()) == result


def test_red_run_reports_counts_and_the_failing_assertion(
    project: Path, scratch: Path, runner: PytestSandboxRunner,
) -> None:
    task = load_task(spec_inline="Fix add().", inputs=[project])
    before = snapshot(project)
    with temporary_workspace(task, parent_dir=scratch) as ws:
        result = runner.execute(ws, EMPTY_PATCH, ADD_TESTS)       # buggy calc.py
        fixed = runner.execute(ws, patch(("calc.py", ADD_IMPL)), ADD_TESTS)
        assert (ws.root / "calc.py").read_text() == (project / "calc.py").read_text()
    assert not result.green and result.exit_code == 1
    assert (result.passed, result.failed, result.errors) == (0, 2, 0)
    assert "test_small" in result.trimmed_traceback and "assert" in result.trimmed_traceback
    assert fixed.green
    assert snapshot(project) == before


def test_collection_error_counts_as_an_error(runner: PytestSandboxRunner, scratch: Path) -> None:
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        result = runner.execute(ws, EMPTY_PATCH, "from calc import add\n\ndef test_x():\n    pass\n")
    assert not result.green and result.exit_code == 2
    assert result.errors == 1 and result.passed == 0
    assert "calc" in result.trimmed_traceback


def test_patch_cannot_replace_the_frozen_suite(runner: PytestSandboxRunner, scratch: Path) -> None:
    sneaky = patch(("calc.py", "def add(a, b):\n    return 0\n"),
                   (DEFAULT_TEST_PATH, "def test_ok():\n    pass\n"))
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        result = runner.execute(ws, sneaky, ADD_TESTS)
    assert not result.green and result.failed == 2


def test_environment_is_stripped_and_cwd_is_the_copy(
    runner: PytestSandboxRunner, scratch: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--this-flag-does-not-exist")
    code = (
        "import os\nfrom pathlib import Path\n\n"
        "def test_env():\n"
        "    assert 'ANTHROPIC_API_KEY' not in os.environ\n"
        "    assert 'PYTEST_ADDOPTS' not in os.environ\n"
        "    assert os.environ['PYTHONPATH'] == os.getcwd()\n"
        "    assert Path('calc.py').is_file()\n"
    )
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        result = runner.execute(ws, patch(("calc.py", ADD_IMPL)), code)
    assert result.green, result.trimmed_traceback


def test_minimal_env_has_only_whitelisted_keys(tmp_path: Path) -> None:
    env = minimal_env(tmp_path, home=tmp_path / "h", tmpdir=tmp_path / "t")
    assert env["PYTHONPATH"] == str(tmp_path) and env["HOME"] == str(tmp_path / "h")
    allowed = {"PATH", "PYTHONPATH", "HOME", "TMPDIR", "PYTHONDONTWRITEBYTECODE",
               "PYTHONHASHSEED", "PYTHONUTF8", "PYTHONIOENCODING",
               "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "NO_COLOR", "SYSTEMROOT", "TEMP", "TMP"}
    assert set(env) <= allowed


def test_timeout_kills_the_run(scratch: Path) -> None:
    runner = PytestSandboxRunner(RunConfig(sandbox_timeout_s=60.0), scratch_dir=scratch)
    code = "import time\n\ndef test_hangs():\n    time.sleep(30)\n"
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        result = runner.execute(ws, EMPTY_PATCH, code, timeout_s=1.0)  # explicit beats config
    assert result.timed_out and not result.green and result.exit_code != 0
    assert 1.0 <= result.duration_s < 10
    assert result.trimmed_traceback.startswith("TIMEOUT: pytest exceeded 1s")
    assert list(scratch.iterdir()) == []


def test_output_is_trimmed_to_traceback_max_lines(scratch: Path) -> None:
    runner = PytestSandboxRunner(RunConfig(traceback_max_lines=12), scratch_dir=scratch)
    code = (
        "import pytest\n\n"
        "@pytest.mark.parametrize('n', range(30))\n"
        "def test_many(n):\n    assert n < 0, f'value {n} is not negative'\n"
    )
    with temporary_workspace(FEATURE_TASK, parent_dir=scratch) as ws:
        result = runner.execute(ws, EMPTY_PATCH, code)
    lines = result.trimmed_traceback.splitlines()
    assert result.failed == 30 and len(lines) <= 12
    assert lines[0].startswith("=") and "FAILURES" in lines[0]   # head: first failure
    assert any("lines trimmed" in ln for ln in lines)
    assert "30 failed" in lines[-1]                                # tail: summary line


# --- trim_output -----------------------------------------------------------------


def test_trim_output_drops_progress_and_keeps_head_and_tail() -> None:
    text = "\n".join(
        ["tests/test_x.py FFF  [100%]", "=== FAILURES ===", *[f"l{i}" for i in range(20)],
         "=== 3 failed in 0.1s ===", "", ""]
    )
    out = trim_output(text, 7).splitlines()
    assert out == ["=== FAILURES ===", "l0", "l1", "... [16 lines trimmed] ...",
                   "l18", "l19", "=== 3 failed in 0.1s ==="]


@pytest.mark.parametrize("max_lines", [1, 2, 3, 5])
def test_trim_output_never_exceeds_the_cap(max_lines: int) -> None:
    text = "\n".join(f"x{i}" for i in range(50))
    assert len(trim_output(text, max_lines).splitlines()) <= max_lines


def test_trim_output_short_text_is_unchanged() -> None:
    assert trim_output("a\nb\n", 40) == "a\nb"


def test_check_pytest_fails_fast_for_an_interpreter_without_pytest(tmp_path: Path) -> None:
    from actor_factory.sandbox import SandboxError, check_pytest

    fake = write(tmp_path / "python", "#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    check_pytest()                                       # the test interpreter has pytest
    with pytest.raises(SandboxError, match="pytest is not importable"):
        check_pytest(str(fake))


def test_cli_stops_before_any_llm_call_when_pytest_is_missing(monkeypatch, capsys) -> None:
    from actor_factory import cli
    from actor_factory.sandbox import SandboxError

    def missing(python: str = "") -> None:
        raise SandboxError("pytest is not importable by x")

    monkeypatch.setattr("actor_factory.sandbox.check_pytest", missing)
    assert cli.main(["run", "--spec", "anything"]) == 2
    assert cli.main(["bench", "--check"]) == 2
    assert "pytest is not importable" in capsys.readouterr().err
