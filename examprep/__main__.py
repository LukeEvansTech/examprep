"""``python -m examprep serve``: run the pages with uvicorn (HOST and PORT from the environment)."""

from __future__ import annotations

import os
import sys

from fieldkit import logs  # type: ignore[import-untyped,import-not-found]

from .config import Settings
from .web import create_app


def main(argv: list[str]) -> int:
    """Run the named command; only ``serve`` exists."""
    if argv != ["serve"]:
        print("usage: python -m examprep serve", file=sys.stderr)
        return 2
    import uvicorn  # pylint: disable=import-outside-toplevel

    logs.setup()
    uvicorn.run(
        create_app(Settings.load()),
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8080")),
        log_config=None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
