"""Tester: StructuredSpec only -> pytest suite. Never sees any implementation."""

from actor_factory.actors.base import STRING, RoleActor, RoleReply, object_schema
from actor_factory.actors.llm import LLMClient
from actor_factory.sandbox import DEFAULT_TEST_PATH
from actor_factory.schemas import StructuredSpec, TestSuiteArtifact

__all__ = ["TesterActor"]


class TesterActor(RoleActor):
    """The method takes a spec and nothing else, so no code can be passed in.

    It is called again only when the first suite failed pytest collection. The
    second prompt then includes the Tester's own earlier suite.
    """

    __test__ = False                       # not a pytest test class
    role = "tester"
    system = """\
You are the Tester in a code repair and feature pipeline. Write a pytest suite from the spec and interface contract. The implementation is being written separately and you will not see it.

- Cover every requirement, acceptance criterion and edge case. Assert only behaviour the spec states.
- Work out every expected value step by step from the requirements before you write it. All requirements hold in every test: a rule about clocks, ordering or limits also applies where the test is about something else. Examples in the spec can be wrong; the requirements decide.
- If the code stores or returns nested collections (dicts, lists, sets), write at least one aliasing test: change a nested collection inside an input after passing it in, or inside a returned value, then assert that the stored state, the caller's input and later results are unaffected. Leave this out only where the spec says that data is shared or changed in place.
- Keep inputs plain (e.g. times that only go up) unless the test is about that very rule.
- Import only names declared in interface.source, from the module at interface.module_path ("solution/merge.py" is imported as solution.merge), and names listed in modules, each from the module it is listed under. Never guess or fall back to another module.
- Use dict keys and formats exactly as the spec gives them. If it doesn't give one that a test needs, leave that test out.
- Use only pytest and the standard library. No network, no sleeping, no skipped tests.
- test_code: one complete Python file.
- rationale: at most two sentences."""
    schema = object_schema(test_code=STRING, rationale=STRING)

    def __init__(self, llm: LLMClient) -> None:
        super().__init__(llm)
        self._previous: str | None = None

    def generate_tests(self, spec: StructuredSpec) -> RoleReply[TestSuiteArtifact]:
        user = f"<spec>\n{spec.to_json()}\n</spec>"
        if self._previous is not None:
            user += ("\n\nYour previous suite below could not be collected by pytest (a syntax error, "
                     "a bad import or no tests). Write a corrected one.\n"
                     f"<previous_suite>\n{self._previous}\n</previous_suite>")
        data, usage = self._ask(user)
        suite = self._decode(TestSuiteArtifact, {**data, "test_path": DEFAULT_TEST_PATH})
        self._previous = suite.test_code
        return RoleReply(suite, usage)
