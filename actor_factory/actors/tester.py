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
- Import only names declared in interface.source, from the module at interface.module_path ("solution/merge.py" is imported as solution.merge).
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
