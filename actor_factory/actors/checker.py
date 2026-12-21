"""Logic Checker: one history-free judgment per round -> CheckerVerdict."""

from actor_factory.actors.base import STRING, RoleActor, RoleReply, object_schema
from actor_factory.schemas import CheckerVerdict, VerificationBundle

__all__ = ["LogicCheckerActor"]


class LogicCheckerActor(RoleActor):
    role = "checker"
    system = """\
You are the Logic Checker in a code repair and feature pipeline. Judge this round's patch and tests against the spec and interface contract.

- FAIL with target "code": the patch invents APIs, contradicts or misses a requirement, breaks a signature, or special-cases the tests.
- FAIL with target "tests": a test asserts behaviour the spec never states or contradicts. Only blame the tests if you can name that assertion.
- PASS with target "none": the code meets the spec and the tests are fair.
- Failing tests alone don't decide the target. Work out which side is wrong.
- reason: exactly one sentence, naming the requirement or assertion concerned."""
    schema = object_schema(
        verdict={"type": "string", "enum": ["PASS", "FAIL"]},
        target={"type": "string", "enum": ["code", "tests", "none"]},
        reason=STRING,
    )

    def check(self, bundle: VerificationBundle) -> RoleReply[CheckerVerdict]:
        data, usage = self._ask(f"<round>\n{bundle.to_json()}\n</round>")
        if data["target"] == "none":       # FAIL + none is then rejected by the record
            data["target"] = None
        return RoleReply(self._decode(CheckerVerdict, data), usage)
