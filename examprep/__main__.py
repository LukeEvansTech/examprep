"""The command line.

``python -m examprep serve``: the pages with uvicorn (HOST and PORT from the environment) and the
reminder on its schedule. ``remind`` checks for due questions now; ``push-test`` sends every
registered phone one fixed alert.
"""

from __future__ import annotations

import os
import sys

from fieldkit import logs, push  # type: ignore[import-untyped,import-not-found]

from . import remind
from .config import Settings
from .db import open_db
from .web import create_app


def main(argv: list[str]) -> int:
    """Run the named command."""
    if len(argv) != 1 or argv[0] not in ("serve", "remind", "push-test"):
        print("usage: python -m examprep serve|remind|push-test", file=sys.stderr)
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
    import uvicorn  # pylint: disable=import-outside-toplevel

    app = create_app(s, db)
    remind.start(db, s)
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8080")),
        log_config=None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
