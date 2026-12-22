"""Phase-progress report for the Actor Factory repo.

Measures the repo instead of estimating it. A deliverable earns
    60% if its required symbols/files exist in non-stub code,
    30% for the fraction of its mapped pytest tests that pass,
    10% if every file involved is committed and unmodified.
Tests and commit credit only count once something is implemented. Evidence-only
deliverables (live runs, benchmark tasks, results) score by evidence found.

Writes progress_report.html, progress.svg and progress.json. Reads the repo
only: no application file is changed. Stdlib only.

    uv run python .claude/skills/phase-progress/scripts/progress_report.py [--out DIR]
        [--no-tests] [--lld PATH] [--runs-dir DIR]
"""

import argparse
import ast
import datetime as dt
import fnmatch
import html
import json
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

W_IMPL, W_TEST, W_COMMIT = 0.6, 0.3, 0.1
MIN_TASKS = 8                              # overview: "8-10 core tasks"

# --- what each phase must deliver ----------------------------------------------------
# symbols: (glob, name) — name defined (def/class/assignment) in a non-stub file
# files:   paths that must exist and be non-stub
# grep:    (glob, regex) — text present in matching files
# partial: (glob, name, credit, note) — alternative implementation, partial credit
# tests:   "file::name-glob" patterns matched against pytest results
# evidence: name of an evidence function (scores 0..1 by itself)

PHASES = [
    {"id": 1, "name": "Phase 1 · Skeleton, schemas, inputs, sandbox", "deliverables": [
        {"name": "Project skeleton & config",
         "files": ["pyproject.toml", "actor_factory/__init__.py", "actor_factory/config.py"],
         "symbols": [("actor_factory/config.py", "MODEL_ID")],
         "tests": ["tests/test_schemas.py::*"]},
        {"name": "Schemas (frozen JSON records)",
         "symbols": [("actor_factory/schemas.py", n) for n in
                     ("RunConfig", "TaskInput", "StructuredSpec", "PatchArtifact",
                      "TestRunResult", "CheckerVerdict", "RunReport", "RunOutcome")],
         "tests": ["tests/test_schemas.py::*"]},
        {"name": "Input loading (spec sources, ignore rules, caps)",
         "symbols": [("actor_factory/inputs/*.py", "load_task")],
         "tests": ["tests/test_inputs.py::*"]},
        {"name": "Sandbox (staged workspace + pytest runner)",
         "symbols": [("actor_factory/sandbox/*.py", n) for n in
                     ("temporary_workspace", "PytestSandboxRunner")],
         "tests": ["tests/test_sandbox.py::*"]},
    ]},
    {"id": 2, "name": "Phase 2 · Actors, supervisor, tests", "deliverables": [
        {"name": "LLM client (Claude CLI + fake)",
         "symbols": [("actor_factory/actors/llm.py", n) for n in
                     ("ClaudeCodeCLIClient", "FakeLLMClient")],
         "tests": ["tests/test_supervisor_actors.py::test_cli*",
                   "tests/test_supervisor_actors.py::test_clients*"]},
        {"name": "Role actors (Planner, Builder, Tester, Checker)",
         "symbols": [("actor_factory/actors/*.py", n) for n in
                     ("PlannerActor", "BuilderActor", "TesterActor", "LogicCheckerActor")],
         "tests": ["tests/test_supervisor_actors.py::test_planner*",
                   "tests/test_supervisor_actors.py::test_builder*",
                   "tests/test_supervisor_actors.py::test_tester*",
                   "tests/test_supervisor_actors.py::test_signatures*",
                   "tests/test_supervisor_actors.py::test_bad_model*"]},
        {"name": "Guardrails, routing, message log",
         "symbols": [("actor_factory/supervisor/*.py", n) for n in
                     ("GuardrailPolicy", "ast_sha256", "decide_next", "MessageLog")],
         "tests": ["tests/test_supervisor_actors.py::test_ast*",
                   "tests/test_supervisor_actors.py::test_policy*",
                   "tests/test_supervisor_actors.py::test_pytest_config*",
                   "tests/test_supervisor_actors.py::test_decide*",
                   "tests/test_supervisor_actors.py::test_message_log*"]},
        {"name": "Supervisor controller (run_task loop)",
         "symbols": [("actor_factory/supervisor/controller.py", n) for n in
                     ("SupervisorController", "run_task")],
         "tests": ["tests/test_supervisor_actors.py::test_verified*",
                   "tests/test_supervisor_actors.py::test_repair*",
                   "tests/test_supervisor_actors.py::test_repeated*",
                   "tests/test_supervisor_actors.py::test_round_cap*",
                   "tests/test_supervisor_actors.py::test_budget*",
                   "tests/test_supervisor_actors.py::test_errored*",
                   "tests/test_ito*.py::*",
                   "tests/test_supervisor_repair_freeze_cycle*::*"]},
        {"name": "Live end-to-end run on 1 task (in runs/)", "evidence": "live_run"},
    ]},
    {"id": 3, "name": "Phase 3 · Holdout grader, HTML report, CLI resume", "deliverables": [
        {"name": "Holdout grader (grading/)",
         "symbols": [("actor_factory/grading/*.py", "HoldoutGrader")],
         "partial": [("actor_factory/supervisor/controller.py", "_grade", 0.5,
                      "holdout runs inline in controller._grade; grading/ is a stub")],
         "tests": ["tests/test_grading*.py::*",
                   "tests/test_supervisor_actors.py::test_holdout*"]},
        {"name": "Outcome classification",
         "symbols": [("actor_factory/**/*.py", "classify_outcome")],
         "tests": ["tests/test_supervisor_actors.py::test_classify*"]},
        {"name": "HTML report exporter (drift UI)",
         "symbols": [("actor_factory/report/*.py", "render_html")],
         "tests": ["tests/test_report*.py::*"]},
        {"name": "CLI run / resume",
         "files": ["actor_factory/cli.py"],
         "symbols": [("actor_factory/supervisor/*.py", "resume_task")],
         "grep": [("actor_factory/cli.py", r"\bresume\b")],
         "tests": ["tests/test_cli*.py::*", "tests/test_resume*.py::*"]},
        {"name": "Run state persisted for resume (state.json)",
         "grep": [("actor_factory/**/*.py", r"state\.json[\"']")],   # a path literal, not a doc mention
         "tests": ["tests/test_resume*.py::*"]},
    ]},
    {"id": 4, "name": "Phase 4 · Matched baseline & benchmark", "deliverables": [
        {"name": "Single-agent baseline",
         "symbols": [("actor_factory/baseline/*.py", "SingleAgentBaseline")],
         "tests": ["tests/test_baseline*.py::*"]},
        {"name": f"Benchmark tasks (≥{MIN_TASKS} with spec, holdout, reference)",
         "evidence": "benchmark_tasks"},
        {"name": "Benchmark runner / metrics",
         "symbols": [("actor_factory/benchmark/*.py", n) for n in
                     ("run_benchmark", "summarize", "check_tasks")],
         "tests": ["tests/test_bench*.py::*"]},
        {"name": "Full run: both systems on every task", "evidence": "full_run"},
    ]},
]

STALE_MARKERS = [("actor_factory/__main__.py", r"schema stage|not implemented yet"),
                 ("README.md", r"[Ww]ork in progress|scaffold")]


# --- repo facts ------------------------------------------------------------------------

def sh(args: list[str], cwd: Path) -> str:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True).stdout


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.tracked = set(sh(["git", "ls-files"], root).splitlines())
        self.dirty: dict[str, str] = {}
        for line in sh(["git", "status", "--porcelain", "--untracked-files=all"], root).splitlines():
            self.dirty[line[3:].strip('"')] = line[:2].strip() or "?"
        self.head = sh(["git", "log", "-1", "--format=%h %s (%cs)"], root).strip()
        self.branch = sh(["git", "branch", "--show-current"], root).strip()
        self._defs: dict[str, set[str] | None] = {}

    def glob(self, pattern: str) -> list[str]:
        out = []
        for p in self.root.glob(pattern):
            rel = p.relative_to(self.root).as_posix()
            if p.is_file() and not rel.startswith((".venv/", ".git/", ".claude/")) \
                    and "__pycache__" not in rel:
                out.append(rel)
        return sorted(out)

    def defs(self, rel: str) -> set[str] | None:
        """Names defined in a .py file; None if it is a stub (docstring/pass only)."""
        if rel not in self._defs:
            try:
                tree = ast.parse((self.root / rel).read_text("utf-8"))
            except (OSError, SyntaxError, ValueError):
                self._defs[rel] = None
                return None
            self._defs[rel] = None if is_stub(tree) else defined_names(tree)
        return self._defs[rel]

    def committed(self, rel: str) -> bool:
        return rel in self.tracked and rel not in self.dirty


def is_stub(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue                       # docstring or `...`
        if isinstance(node, ast.Pass):
            continue
        return False
    return True


def defined_names(tree: ast.Module) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def stub_packages(repo: Repo) -> list[str]:
    """Packages whose every module is docstring-only."""
    out = []
    for init in repo.glob("actor_factory/**/__init__.py"):
        pkg = str(Path(init).parent)
        mods = [m for m in repo.glob(f"{pkg}/*.py")]
        if all(repo.defs(m) is None for m in mods):
            out.append(pkg + "/")
    return out


def lld_missing(repo: Repo, lld: Path | None) -> list[str]:
    """Files in the LLD's module-layout tree that are not in the repo."""
    if lld is None or not lld.is_file():
        return []
    text = lld.read_text("utf-8")
    m = re.search(r"```text\n(actor_factory/\n.*?)```", text, re.S)
    if not m:
        return []
    stack: list[str] = []
    missing = []
    for line in m.group(1).splitlines()[1:]:
        hit = re.match(r"^((?:│   |    )*)[├└]── (\S+)", line)
        if not hit:
            if line.strip():
                break                      # the next tree (tasks/, runs/) starts here
            continue
        depth = len(hit.group(1)) // 4
        name = hit.group(2)
        stack = stack[:depth] + [name.rstrip("/")]
        rel = "actor_factory/" + "/".join(stack)
        if not name.endswith("/") and not (repo.root / rel).exists():
            missing.append(rel)
    return missing


# --- tests -------------------------------------------------------------------------------

def run_tests(root: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "junit.xml"
        proc = subprocess.run(
            ["uv", "run", "--extra", "dev", "pytest", "-q", "-p", "no:cacheprovider",
             "--continue-on-collection-errors", f"--junitxml={xml}"], cwd=root, capture_output=True, text=True)
        cases = {}
        collection_errors = []
        duration = 0.0
        if xml.exists():
            suite = ET.parse(xml).getroot()
            for case in suite.iter("testcase"):
                if not case.get("classname"):          # a module that failed to collect
                    file = module_file(root, case.get("name", ""))
                    collection_errors.append(file)
                    cases[f"{file}::<collection error>"] = "failed"
                    continue
                mod = case.get("classname", "").split(".")
                # "tests.test_x" or "tests.test_x.TestClass"
                file = "/".join(p for p in mod if not p[:1].isupper()) + ".py"
                name = case.get("name", "")
                ok = not any(c.tag in ("failure", "error") for c in case)
                skipped = any(c.tag == "skipped" for c in case)
                cases[f"{file}::{name}"] = "skipped" if skipped else ("passed" if ok else "failed")
                duration += float(case.get("time", 0) or 0)
        tail = proc.stdout.strip().splitlines()[-1:] or [proc.stderr.strip()[-200:]]
        return {"ran": True, "exit_code": proc.returncode, "cases": cases,
                "collection_errors": collection_errors,
                "duration_s": round(duration, 2), "summary": tail[0]}


def module_file(root: Path, dotted: str) -> str:
    """Map pytest's dotted module name back to its file, even for odd names
    such as `test_x.py.py`."""
    for f in root.glob("tests/**/*.py"):
        rel = f.relative_to(root).as_posix()
        if rel.removesuffix(".py").replace("/", ".") == dotted:
            return rel
    return dotted


def match_tests(tests: dict, patterns: list[str]) -> list[tuple[str, str]]:
    return [(k, v) for k, v in tests["cases"].items()
            if any(fnmatch.fnmatch(k, p) for p in patterns)]


# --- evidence -----------------------------------------------------------------------------

def load_reports(runs_dir: Path) -> list[dict]:
    out = []
    for p in sorted(runs_dir.glob("*/report.json")):
        try:
            out.append(json.loads(p.read_text("utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
    return out


def evidence(kind: str, repo: Repo, reports: list[dict]) -> tuple[float, str]:
    scored = [r for r in reports if r.get("error") is None]
    if kind == "live_run":
        af = [r for r in scored if r.get("system") == "actor_factory"]
        return (1.0 if af else 0.0,
                f"{len(af)} scored actor_factory report(s) in runs/" if af else
                "no runs/*/report.json found — any manual smoke run elsewhere is not counted")
    if kind == "benchmark_tasks":
        tasks = [p for p in (repo.root / "tasks").glob("*") if p.is_dir()]
        complete = [t for t in tasks if (t / "spec.md").is_file()
                    and (t / "holdout" / "test_holdout.py").is_file()
                    and (t / "reference").is_dir()]
        return (min(len(complete) / MIN_TASKS, 1.0),
                f"{len(complete)} complete of {len(tasks)} task dir(s); target {MIN_TASKS}")
    if kind == "full_run":
        tasks = {p.name for p in (repo.root / "tasks").glob("*") if p.is_dir()}
        both = {t for t in tasks
                if {r.get("system") for r in scored if r.get("task_id") == t}
                >= {"actor_factory", "single_agent_baseline"}}
        need = max(len(tasks), MIN_TASKS)
        return (min(len(both) / need, 1.0),
                f"{len(both)} task(s) with scored reports from both systems; need {need}")
    raise ValueError(kind)


# --- scoring ----------------------------------------------------------------------------

def score(d: dict, repo: Repo, tests: dict, reports: list[dict]) -> dict:
    if "evidence" in d:
        frac, note = evidence(d["evidence"], repo, reports)
        return {"name": d["name"], "kind": "evidence", "score": frac, "impl": None,
                "tests": None, "committed": None, "files": [], "notes": [note]}

    checks, found, files, notes = 0, 0.0, set(), []
    for rel in d.get("files", []):
        checks += 1
        path = repo.root / rel
        ok = path.is_file() and (not rel.endswith(".py") or repo.defs(rel) is not None)
        found += ok
        if ok:
            files.add(rel)
        else:
            notes.append(f"missing or stub: {rel}")
    for pattern, name in d.get("symbols", []):
        checks += 1
        hits = [f for f in repo.glob(pattern) if f.endswith(".py") and not f.startswith("tests/")
                and (defs := repo.defs(f)) is not None and (name == "*" or name in defs)]
        if hits:
            found += 1
            files.update(hits)
        else:
            notes.append(f"not found: {name} in {pattern}")
    for pattern, regex in d.get("grep", []):
        checks += 1
        hits = [f for f in repo.glob(pattern)
                if re.search(regex, (repo.root / f).read_text("utf-8", "replace"))]
        if hits:
            found += 1
            files.update(hits)
        else:
            notes.append(f"no match for /{regex}/ in {pattern}")
    impl = found / checks if checks else 0.0
    if impl < 1 and d.get("partial"):
        for pattern, name, credit, why in d["partial"]:
            hits = [f for f in repo.glob(pattern)
                    if (defs := repo.defs(f)) is not None and name in defs]
            if hits and credit > impl:
                impl = credit
                files.update(hits)
                notes.append(f"partial: {why}")

    matched = match_tests(tests, d.get("tests", [])) if tests["ran"] else []
    passed = sum(v == "passed" for _, v in matched)
    test_frac = passed / len(matched) if matched else 0.0
    if not tests["ran"]:
        notes.append("tests not run (--no-tests): test credit is 0")
    elif d.get("tests") and not matched:
        notes.append("no tests found for this deliverable")
    elif broken := [k.split("::")[0] for k, _ in matched if k.endswith("<collection error>")]:
        notes.append(f"test file fails to collect: {', '.join(broken)}")
    if tests["ran"] and passed < len(matched):
        notes.append(f"{len(matched) - passed} mapped test(s) not passing")
    test_files = {k.split("::")[0] for k, _ in matched}
    involved = sorted(files | test_files)
    committed = bool(involved) and all(repo.committed(f) for f in involved)
    uncommitted = [f for f in involved if not repo.committed(f)]

    total = 0.0
    if impl > 0:
        total = W_IMPL * impl + W_TEST * test_frac + W_COMMIT * committed
    return {"name": d["name"], "kind": "code", "score": total, "impl": impl,
            "tests": {"passed": passed, "total": len(matched)}, "committed": committed,
            "uncommitted": uncommitted, "files": involved, "notes": notes}


def status_of(d: dict) -> str:
    if d["score"] >= 0.999:
        return "done"
    if d["kind"] == "code" and d["impl"] and d["impl"] >= 0.999 and d["tests"]["total"] \
            and d["tests"]["passed"] == d["tests"]["total"]:
        return "uncommitted"
    return "partial" if d["score"] > 0 else "not started"


def build(root: Path, run_pytest: bool, lld: Path | None, runs_dir: Path) -> dict:
    repo = Repo(root)
    tests = run_tests(root) if run_pytest else {"ran": False, "cases": {}, "summary": "not run"}
    reports = load_reports(runs_dir)
    phases = []
    for ph in PHASES:
        ds = [score(d, repo, tests, reports) for d in ph["deliverables"]]
        for d in ds:
            d["status"] = status_of(d)
        pct = 100 * sum(d["score"] for d in ds) / len(ds)
        phases.append({"id": ph["id"], "name": ph["name"], "pct": round(pct, 1),
                       "deliverables": ds})
    overall = sum(p["pct"] for p in phases) / len(phases)
    stale = []
    for rel, regex in STALE_MARKERS:
        p = root / rel
        if p.is_file() and (m := re.search(regex, p.read_text("utf-8", "replace"))):
            stale.append(f"{rel}: “{m.group(0)}”")
    live = [{"run_id": r.get("run_id"), "system": r.get("system"), "task_id": r.get("task_id"),
             "outcome": r.get("outcome"), "wall_clock_s": (r.get("usage") or {}).get("wall_clock_s"),
             "rounds": len(r.get("rounds") or []), "scored": r.get("error") is None}
            for r in reports]
    return {
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "repo": root.name, "branch": repo.branch, "head": repo.head,
        "weights": {"implemented": W_IMPL, "tests_passing": W_TEST, "committed": W_COMMIT},
        "tests": {k: v for k, v in tests.items() if k != "cases"} | {
            "total": len(tests["cases"]),
            "passed": sum(v == "passed" for v in tests["cases"].values()),
            "failed": [k for k, v in tests["cases"].items() if v == "failed"]},
        "overall_pct": round(overall, 1), "phases": phases,
        "stub_packages": stub_packages(repo), "lld_missing": lld_missing(repo, lld),
        "uncommitted_files": sorted(repo.dirty), "stale_docs": stale,
        "live_runs": live, "runs_dir": str(runs_dir),
    }


# --- rendering ---------------------------------------------------------------------------

E = html.escape
STATUS = {"done": ("✓", "Done"), "uncommitted": ("●", "Built, uncommitted"),
          "partial": ("◐", "Partial"), "not started": ("○", "Not started")}


def bars_svg(data: dict, standalone: bool = False) -> str:
    """One done/remaining bar per phase plus an overall bar. Titles sit above
    their bars and percentages in a reserved right column, so nothing overlaps."""
    width, left, right_col, bar_h, row_h = 780, 2, 170, 18, 58
    bar_w = width - left - right_col
    rows = [(p["name"], p["pct"]) for p in data["phases"]] + [("Overall", data["overall_pct"])]
    height = row_h * len(rows) + 12
    style = ("<style>.t{font:600 13px system-ui,sans-serif;fill:#191919}"
             ".s{font:12px system-ui,sans-serif;fill:#666}.done{fill:#257de0}"
             ".rest{fill:#efefef}@media (prefers-color-scheme:dark){.t{fill:#efefef}"
             ".s{fill:#9c9c9c}.done{fill:#338ced}.rest{fill:#383838}}</style>")
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
           f'width="100%" role="img" aria-label="Percent complete per phase">', style]
    if standalone:
        out.append(f'<rect width="{width}" height="{height}" fill="#fff"/>')
    for i, (name, pct) in enumerate(rows):
        y = i * row_h + 18
        done_w = bar_w * pct / 100
        tip = f"{name}: {pct:.0f}% complete, {100 - pct:.0f}% remaining"
        out.append(f'<g><title>{E(tip)}</title>')
        out.append(f'<text class="t" x="{left}" y="{y}">{E(name)}</text>')
        out.append(f'<rect class="rest" x="{left}" y="{y + 8}" width="{bar_w}" '
                   f'height="{bar_h}" rx="4"/>')
        if done_w > 0:
            out.append(f'<rect class="done" x="{left}" y="{y + 8}" width="{max(done_w, 4):.1f}" '
                       f'height="{bar_h}" rx="4"/>')
        out.append(f'<text class="t" x="{width - right_col + 12}" y="{y + 22}">{pct:.0f}%</text>')
        out.append(f'<text class="s" x="{width - right_col + 64}" y="{y + 22}">'
                   f'{100 - pct:.0f}% left</text></g>')
    out.append("</svg>")
    return "".join(out)


def render_html(data: dict) -> str:
    t = data["tests"]
    phase_html = []
    for p in data["phases"]:
        rows = []
        for d in p["deliverables"]:
            icon, label = STATUS[d["status"]]
            if d["kind"] == "evidence":
                impl = tests = commit = "—"
            else:
                impl = f"{100 * d['impl']:.0f}%"
                tests = (f"{d['tests']['passed']}/{d['tests']['total']}"
                         if d["tests"]["total"] else "none")
                commit = "yes" if d["committed"] else "no"
            notes = "<br>".join(E(n) for n in d["notes"]) or "&nbsp;"
            rows.append(
                f"<tr><td>{E(d['name'])}</td><td><span class='chip {d['status'].replace(' ', '-')}'>"
                f"{icon} {label}</span></td><td class='n'>{impl}</td><td class='n'>{tests}</td>"
                f"<td class='n'>{commit}</td><td class='n'><b>{100 * d['score']:.0f}%</b></td>"
                f"<td class='note'>{notes}</td></tr>")
        phase_html.append(
            f"<section><h2>{E(p['name'])} <span class='pct'>{p['pct']:.0f}% complete · "
            f"{100 - p['pct']:.0f}% remaining</span></h2><table><thead><tr><th>Deliverable</th>"
            "<th>Status</th><th>Built</th><th>Tests passing</th><th>Committed</th><th>Score</th>"
            f"<th>Notes</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>")

    remaining = [f"<li><b>{E(d['name'])}</b> ({E(p['name'].split(' · ')[0])}, "
                 f"{100 - 100 * d['score']:.0f}% left){' — ' + E(d['notes'][0]) if d['notes'] else ''}</li>"
                 for p in data["phases"] for d in p["deliverables"] if d["status"] != "done"]

    def ul(items: list[str], empty: str) -> str:
        return "<ul>" + "".join(f"<li>{E(i)}</li>" for i in items) + "</ul>" if items \
            else f"<p class='muted'>{empty}</p>"

    live = data["live_runs"]
    live_html = ("<table><thead><tr><th>Run</th><th>System</th><th>Task</th><th>Outcome</th>"
                 "<th>Rounds</th><th>Wall clock</th><th>Scored</th></tr></thead><tbody>" + "".join(
                     f"<tr><td>{E(str(r['run_id']))}</td><td>{E(str(r['system']))}</td>"
                     f"<td>{E(str(r['task_id']))}</td><td>{E(str(r['outcome']))}</td>"
                     f"<td class='n'>{r['rounds']}</td><td class='n'>{r['wall_clock_s'] or 0:.1f}s</td>"
                     f"<td class='n'>{'yes' if r['scored'] else 'no'}</td></tr>" for r in live)
                 + "</tbody></table>") if live else (
        f"<p class='muted'>No <code>report.json</code> under <code>{E(data['runs_dir'])}</code>. "
        "There are <b>no live timings</b> yet.</p>")

    w = data["weights"]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Actor Factory: phase progress</title>
<style>
:root{{--bg:#f9f9f9;--card:#fff;--ink:#191919;--ink2:#666;--line:#e3e3e3;--blue:#257de0}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0b0b0b;--card:#191919;--ink:#efefef;--ink2:#9c9c9c;--line:#333;--blue:#338ced}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif}}
main{{max-width:1080px;margin:0 auto;padding:32px 24px}}h1{{margin:0 0 4px;font-size:24px}}
h2{{font-size:16px;margin:0 0 12px;display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}}
.pct{{font-weight:400;color:var(--ink2);font-size:13px}}.muted{{color:var(--ink2)}}
section,.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px;margin:16px 0}}
.hero{{display:flex;gap:32px;flex-wrap:wrap;align-items:center}}.big{{font-size:56px;font-weight:700;line-height:1}}
.kv{{display:grid;grid-template-columns:auto auto;gap:2px 16px;color:var(--ink2)}}.kv b{{color:var(--ink)}}
table{{width:100%;border-collapse:collapse;font-size:13px}}th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--ink2);font-weight:600}}td.n{{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}}
td.note{{color:var(--ink2);font-size:12px;max-width:360px}}
.chip{{display:inline-block;white-space:nowrap;padding:1px 8px;border-radius:10px;font-size:12px;border:1px solid}}
.chip.done{{color:#006c10;border-color:#0aac23}}.chip.uncommitted{{color:#1757ac;border-color:#257de0}}
.chip.partial{{color:#8a5a00;border-color:#fbb315}}.chip.not-started{{color:#b02a2b;border-color:#dc3c3d}}
@media (prefers-color-scheme:dark){{.chip.done{{color:#0aac23}}.chip.uncommitted{{color:#84b9f3}}.chip.partial{{color:#fbb315}}.chip.not-started{{color:#eb6263}}}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}}.grid .card{{margin:0}}
code{{font-size:12px}}
</style></head><body><main>
<h1>Actor Factory: phase progress</h1>
<p class="muted">Generated {E(data['generated'])} · branch <code>{E(data['branch'])}</code> · HEAD {E(data['head'])}</p>

<div class="card hero">
  <div><div class="big">{data['overall_pct']:.0f}%</div><div class="muted">overall complete · {100 - data['overall_pct']:.0f}% remaining</div></div>
  <div class="kv">
    <span>Tests</span><b>{t['passed']}/{t['total']} passing{'' if t['ran'] else ' (not run)'}</b>
    <span>Test-suite time</span><b>{t.get('duration_s', 0)}s (synthetic, FakeLLMClient)</b>
    <span>Live runs in runs/</span><b>{len(live)}</b>
    <span>Collection errors</span><b>{E(', '.join(t.get('collection_errors') or []) or 'none')}</b>
    <span>Uncommitted files</span><b>{len(data['uncommitted_files'])}</b>
  </div>
</div>

<div class="card">{bars_svg(data)}
<p class="muted">Blue = complete, grey = remaining. Phases are weighted equally; deliverables within a phase are weighted equally.</p></div>

{''.join(phase_html)}

<div class="grid">
<div class="card"><h2>Remaining deliverables</h2><ul>{''.join(remaining) or '<li>None</li>'}</ul></div>
<div class="card"><h2>Stubs &amp; missing modules</h2>
<p><b>Stub packages</b> (docstring only):</p>{ul(data['stub_packages'], 'None.')}
<p><b>In the LLD layout but not in the repo</b> (some exist under other names):</p>{ul(data['lld_missing'], 'None, or LLD not found.')}
<p><b>Stale status text</b>:</p>{ul(data['stale_docs'], 'None found.')}</div>
</div>

<section><h2>Timings: synthetic vs. live</h2>
<p>Pytest uses <code>FakeLLMClient</code>, so its {t.get('duration_s', 0)}s and every timing inside the tests
measure only the fake LLM and local pytest. <b>Only reports from real runs are live.</b></p>{live_html}</section>

<section><h2>Method</h2><p class="muted">For each code deliverable: {w['implemented']:.0%} if its required symbols/files exist in
non-stub code (pro rata), {w['tests_passing']:.0%} for the share of its mapped tests that pass, {w['committed']:.0%} if every file involved
is committed and unmodified. Test and commit credit count only once something is built. Evidence deliverables score by what
exists on disk (<code>runs/*/report.json</code>, <code>tasks/*</code>). Pytest result: {E(t['summary'])}.
Failed tests: {E(', '.join(t['failed']) or 'none')}.</p>
<p class="muted">Uncommitted files: {E(', '.join(data['uncommitted_files']) or 'none')}</p></section>
</main></body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="reports/progress")
    ap.add_argument("--no-tests", action="store_true")
    ap.add_argument("--lld", default=None, help="default: ../docs/lld.md if it exists")
    ap.add_argument("--runs-dir", default="runs")
    args = ap.parse_args()

    root = Path(sh(["git", "rev-parse", "--show-toplevel"], Path.cwd()).strip() or Path.cwd())
    lld = Path(args.lld) if args.lld else root.parent / "docs" / "lld.md"
    runs_dir = (root / args.runs_dir).resolve()
    data = build(root, not args.no_tests, lld, runs_dir)

    out = (root / args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "progress.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")
    (out / "progress.svg").write_text(bars_svg(data, standalone=True), "utf-8")
    (out / "progress_report.html").write_text(render_html(data), "utf-8")

    print(f"overall {data['overall_pct']:.1f}%  tests {data['tests']['passed']}/{data['tests']['total']}")
    for p in data["phases"]:
        print(f"  {p['name']}: {p['pct']:.1f}%")
        for d in p["deliverables"]:
            print(f"    [{d['status']:>11}] {100 * d['score']:5.1f}%  {d['name']}")
    print(f"wrote {out}/progress_report.html, progress.svg, progress.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
