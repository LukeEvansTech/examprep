"""Settings from the environment, read through fieldkit."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from fieldkit import config  # type: ignore[import-untyped,import-not-found]


@dataclass(frozen=True)
class Settings:
    """The settings fieldkit does not read for every app."""

    common: config.Common
    upload_key: str = field(repr=False)  # the importer's Bearer key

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
        return cls(
            common=config.Common.load("EXAMPREP"),
            upload_key=config.env_str("EXAMPREP_UPLOAD_KEY"),
        )
