"""Entry point for `python -m actor_factory`.
Schema stage only: this imports the schemas and reports the pinned run
defaults. The `run` / `resume` CLI (cli.py) is added in a later stage.
"""

import sys

from actor_factory import __version__
from actor_factory.schemas import RunConfig

def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cfg = RunConfig()
    message = (
        f"actor_factory {__version__} (schema stage): model={cfg.model_id} "
        f"effort={cfg.effort} max_rounds={cfg.max_rounds}. "
        "The run/resume CLI is not implemented yet."
    )
    if args:
        print(message, file=sys.stderr)
        return 2
    print(message)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())