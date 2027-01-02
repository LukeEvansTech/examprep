"""The command line.

``python -m examprep serve``: the pages with uvicorn (HOST and PORT from the environment) and the
reminder on its schedule. ``remind`` checks for due questions now; ``push-test`` sends every
registered phone one fixed alert; ``push-forget DEVICE`` removes one phone, by the characters
``push-test`` shows.
"""

from __future__ import annotations

import os
import sys

from fieldkit import logs, push  # type: ignore[import-untyped,import-not-found]

from . import remind
from .config import Settings
from .db import open_db
from .web import create_app

COMMANDS = {"serve": 0, "remind": 0, "push-test": 0, "push-forget": 1}  # words after it


def main(argv: list[str]) -> int:
    """Run the named command."""
    if not argv or COMMANDS.get(argv[0]) != len(argv) - 1:
        print(
            "usage: python -m examprep serve|remind|push-test|push-forget DEVICE",
            file=sys.stderr,
        )
        return 2
    logs.setup()
    s = Settings.load()
    db = open_db(s.db_path)
    if argv[0] == "remind":
        answer = remind.check(db, s.common)
        print(answer)
        return 1 if answer.startswith("failed") else 0
    if argv[0] == "push-test":
        print(push.report(push.test(db, s.common)))
        return 0
    if argv[0] == "push-forget":
        said = push.forget_device(db, argv[1])
        print(said)
        return 0 if said == "removed" else 1
    import uvicorn  # pylint: disable=import-outside-toplevel

    app = create_app(s, db)
    handle = remind.start(db, s)
    try:
        uvicorn.run(
            app,
            host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", "8080")),
            log_config=None,
        )
    finally:
        if handle is not None:
            handle.stop(timeout=2)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
