"""Logic Checker: one history-free judgment per round -> CheckerVerdict."""

import ast
import re

from actor_factory.actors.base import STRING, RoleActor, RoleReply, object_schema
from actor_factory.actors.planner import documented_api, is_test_file
from actor_factory.grading import failed_tests, tests_passed
from actor_factory.schemas import (
    CheckerVerdict, StructuredSpec, TestRunResult, Verdict, VerdictTarget, VerificationBundle,
)

__all__ = ["LogicCheckerActor", "gate_verdict", "render_bundle"]

_REQUIREMENT = re.compile(r"R(\d+)\b")
_INTERFACE = re.compile(r"\b(interface|signature)", re.IGNORECASE)
_QUOTE = re.compile(r'["\u201c]([^"\u201c\u201d]+)["\u201d]')
_MIN_QUOTE_WORDS = 4
_MAX_UNCHANGED_CHARS = 20_000
_ASSUMPTION = re.compile(r"\b(assum|unstated|unspecified)", re.IGNORECASE)


class LogicCheckerActor(RoleActor):
    role = "checker"
    system = """\
You are the Logic Checker in a code repair and feature pipeline. Judge this round's patch and tests against the original spec.

The original spec decides. What the docstrings in documented_api and unchanged_files promise must hold too, unless the original spec says otherwise. The requirements are only a plan made from these: they can be wrong or leave something out.

Work in this order:
1. Go through the original spec rule by rule, and through every documented function, and trace the code for each, including functions the requirements don't mention and files the patch left unchanged. Check order, ties, limits, return shapes and shared or modified data.
2. Check for shared nested state: for every dict, list or set that is stored or returned, follow each nested collection back to where it came from. Look for a missing copy, or a shallow one (dict(x), list(x), copy.copy, a slice) where copy.deepcopy is needed, so that changing an input or a returned value would change stored state, the caller's data or another result. If that breaks the original spec, a docstring or a requirement, it is a FAIL with target "code", even if all tests pass.
3. If tests fail, work out by hand which side is wrong.

- FAIL with target "code" only if you can show one of these: the code (patched or left unchanged) breaks the original spec, a docstring, a numbered requirement as written or the interface contract, or it causes a failing test in the pytest output.
- Never fail the code over an assumption, behaviour the spec leaves open, style, structure, or how something is implemented (a regex, an algorithm). If that is all you found, PASS.
- FAIL with target "tests" only if you can show that a failing test's expected result contradicts the original spec, a docstring, a numbered requirement as written or the interface contract. Never blame a test for its style, coverage or naming, or for relying on a listed assumption.
- PASS with target "none": the code meets the original spec and the docstrings, and no test is wrong.
- reason: exactly one sentence. To fail anything, give the evidence: copy the broken words of the original spec or docstring exactly, in double quotes, or cite the requirement by its ID (e.g. R3) or name the interface. Name the file and function, and give an input that shows the violation. Only mention an assumption if the finding depends on it. To blame tests, also give the full function name of every test you blame."""
    schema = object_schema(
        verdict={"type": "string", "enum": ["PASS", "FAIL"]},
        target={"type": "string", "enum": ["code", "tests", "none"]},
        reason=STRING,
    )

    def check(self, bundle: VerificationBundle) -> RoleReply[CheckerVerdict]:
        data, usage = self._ask(render_bundle(bundle))
        if data["target"] == "none":       # FAIL + none is then rejected by the record
            data["target"] = None
        verdict = self._decode(CheckerVerdict, data)
        return RoleReply(gate_verdict(
            verdict, bundle.spec, bundle.run, sources=_sources(bundle)), usage)


def gate_verdict(verdict: CheckerVerdict, spec: StructuredSpec, run: TestRunResult,
                 *, sources: str = "") -> CheckerVerdict:
    """Overrule a FAIL that has no evidence. The finding is kept in the reason.

    A FAIL must cite an existing requirement or the interface, or quote `sources`
    (the original spec and the existing docstrings) word for word. A FAIL:code must
    also not rest on an assumption, but needs neither when tests fail: then the
    pytest output is the evidence. Without evidence, a FAIL becomes a PASS if
    the tests pass. If they fail, blaming them isn't accepted and the code has
    to be repaired. This checks what the reason cites, not whether it is true.
    """
    passed = tests_passed(run)
    if verdict.target is None or (verdict.target is VerdictTarget.CODE and not passed):
        return verdict
    plain = _plain(sources)
    quoted = [q for q in _QUOTE.findall(verdict.reason)
              if len(_plain(q).split()) >= _MIN_QUOTE_WORDS and _plain(q) in plain]
    own_words = verdict.reason
    for quote in quoted:
        own_words = own_words.replace(quote, "")
    known = {n for n, _ in _numbered(spec.requirements)}
    cited = {int(n) for n in _REQUIREMENT.findall(verdict.reason)}
    if verdict.target is VerdictTarget.CODE and _ASSUMPTION.search(own_words):
        why = "rests on something the spec doesn't state"
    elif not quoted and not cited & known and not _INTERFACE.search(verdict.reason):
        why = "cites no requirement, interface or exact quote"
    else:
        return verdict
    if passed:
        return CheckerVerdict(Verdict.PASS, None, f"Finding not blocking ({why}): {verdict.reason}")
    return CheckerVerdict(Verdict.FAIL, VerdictTarget.CODE,
                          f"The failing tests stand; blaming them {why}: {verdict.reason}")


def render_bundle(bundle: VerificationBundle) -> str:
    """The round as plain text. Each fact appears once, code isn't JSON-escaped,
    and bookkeeping (hashes, IDs, durations) is left out.

    The Planner's examples are left out too: the original spec and the tests say
    the same. Of the tests, only what can matter is shown (see `_tests`).
    """
    spec, run = bundle.spec, bundle.run
    changes = "\n".join(
        f'<deleted path="{c.path}"/>' if c.new_content is None
        else f'<file path="{c.path}">\n{c.new_content}\n</file>' for c in bundle.patch.changes)
    result = (f"exit code {run.exit_code}: {run.passed} passed, {run.failed} failed, "
              f"{run.errors} errors{', timed out' if run.timed_out else ''}")
    passed = tests_passed(run)
    if not passed:
        result += f"\n{run.trimmed_traceback}"
    documented, unchanged = _existing(bundle)
    sections = [
        ("original_spec", bundle.raw_spec),
        ("documented_api", documented),
        ("requirements", "\n".join(f"R{n}: {text}" for n, text in _numbered(spec.requirements))),
        ("assumptions", _bullets(spec.assumptions)),
        ("interface", f"# {spec.interface.module_path}\n{spec.interface.source}"),
        ("patch", changes),
        ("unchanged_files", unchanged),
        ("builder_rationale", bundle.builder_rationale),
        ("tests", _tests(bundle)),
        ("tester_rationale", "" if passed else bundle.tester_rationale),
        ("pytest", result),
    ]
    return "\n\n".join(f"<{tag}>\n{text.strip()}\n</{tag}>" for tag, text in sections if text.strip())


def _existing(bundle: VerificationBundle) -> tuple[str, str]:
    """(what the changed modules' original docstrings promised, the source of the
    unchanged modules). An unchanged module can be wrong as well, so its code is
    shown, up to a limit; beyond that only its docstrings."""
    changed = {c.path for c in bundle.patch.changes}
    documented, unchanged, room = [], [], _MAX_UNCHANGED_CHARS
    for f in bundle.context.files:
        if not f.rel_path.endswith(".py") or f.content is None or is_test_file(f.rel_path):
            continue
        api = documented_api(f.content)
        if not api:
            continue
        if f.rel_path not in changed and not f.truncated and len(f.content) <= room:
            room -= len(f.content)
            unchanged.append(f'<file path="{f.rel_path}">\n{f.content}\n</file>')
        else:
            documented.append(f"# {f.rel_path}\n{api}")
    return "\n".join(documented), "\n".join(unchanged)


def _sources(bundle: VerificationBundle) -> str:
    """Everything a verdict may quote as evidence."""
    return "\n".join([bundle.raw_spec, *(
        documented_api(f.content) for f in bundle.context.files
        if f.rel_path.endswith(".py") and f.content is not None and not is_test_file(f.rel_path))])


def _tests(bundle: VerificationBundle) -> str:
    """The part of the suite worth reading: nothing but the count if all tests
    passed; the failing tests and the helpers around them if their names are
    known; otherwise the whole suite."""
    run, code = bundle.run, bundle.tests.test_code
    if tests_passed(run):
        return "All tests passed; their source is left out."
    failing = set(failed_tests(run))
    try:
        body = ast.parse(code).body
    except (SyntaxError, ValueError):
        return code
    lines, drop, dropped = code.splitlines(), set(), 0
    found = set()
    for node in body:
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            names = {n.name for n in ast.walk(node) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test"):
            names = {node.name}
        else:
            continue
        found |= names
        if names & failing:
            continue
        first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        drop.update(range(first, node.end_lineno + 1))
        dropped += 1
    if not failing or not failing <= found or not dropped:
        return code
    kept = "\n".join(ln for i, ln in enumerate(lines, 1) if i not in drop)
    return re.sub(r"\n{3,}", "\n\n", kept) + f"\n# {dropped} passing test(s) or class(es) left out"


def _plain(text: str) -> str:
    """Text for comparing quotes: no Markdown code marks, single spaces."""
    return " ".join(text.replace("`", "").split()).strip(" .,;:")


def _numbered(requirements: tuple[str, ...]) -> list[tuple[int, str]]:
    """Requirements with their IDs: the Planner's own if every one has a
    distinct ID, otherwise their position."""
    own = [re.match(r"\s*R(\d+)\s*[:.]\s*", r) for r in requirements]
    if all(own) and len({m[1] for m in own}) == len(own):
        return [(int(m[1]), r[m.end():]) for m, r in zip(own, requirements, strict=True)]
    return list(enumerate(requirements, 1))


def _bullets(items: tuple[str, ...]) -> str:
    return "\n".join(f"- {item}" for item in items)
