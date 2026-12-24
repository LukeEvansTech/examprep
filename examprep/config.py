"""Settings from the environment, read through fieldkit."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from fieldkit import config  # type: ignore[import-untyped,import-not-found]


@dataclass(frozen=True)
class Settings:
    """The settings fieldkit does not read for every app."""

    common: config.Common
    upload_key: str = field(repr=False)  # the importer's Bearer key
    allowed_hosts: str = ""  # more host names the pages answer to, comma separated
    sign_out_url: str = (
        ""  # where whatever signs people in signs them out; empty shows no link
    )
    reminder: str = ""  # cron times of the due-for-review alert; empty sends none

    @property
    def db_path(self) -> Path:
        """The file server/main.ts opens: EXAMPREP_DB if set, else <EXAMPREP_DATA>/examprep.db.

        The TypeScript default is ./data/examprep.db, which is fieldkit's default too. It never
        reads EXAMPREP_DATA, so the two differ only when that is set without EXAMPREP_DB.
        """
        path = (
            Path(config.env_str("EXAMPREP_DB"))
            if config.env_str("EXAMPREP_DB")
            else None
        )
        return path or self.common.db_path

    @classmethod
    def load(cls) -> Settings:
        """Read them from EXAMPREP_* variables."""
        # Common.load makes EXAMPREP_DATA (default ./data), which may be unwritable. With only
        # EXAMPREP_DB set, point it at the file's own directory for the call, then restore.
        db = config.env_str("EXAMPREP_DB")
        saved = os.environ.get("EXAMPREP_DATA")
        if db and not config.env_str("EXAMPREP_DATA"):
            os.environ["EXAMPREP_DATA"] = str(Path(db).parent)
        try:
            common = config.Common.load("EXAMPREP")
        finally:
            if saved is None:
                os.environ.pop("EXAMPREP_DATA", None)
            else:
                os.environ["EXAMPREP_DATA"] = saved
        return cls(
            common=common,
            upload_key=config.env_str("EXAMPREP_UPLOAD_KEY"),
            allowed_hosts=config.env_str("EXAMPREP_ALLOWED_HOSTS"),
            sign_out_url=config.env_str("EXAMPREP_SIGN_OUT_URL"),
            reminder=config.env_str("EXAMPREP_REMINDER"),
        )
