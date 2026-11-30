"""Settings from the environment, read through fieldkit."""

from __future__ import annotations

from dataclasses import dataclass, field

from fieldkit import config  # type: ignore[import-untyped,import-not-found]


@dataclass(frozen=True)
class Settings:
    """The settings fieldkit does not read for every app."""

    common: config.Common
    upload_key: str = field(repr=False)  # the importer's Bearer key

    @classmethod
    def load(cls) -> Settings:
        """Read them from EXAMPREP_* variables."""
        return cls(
            common=config.Common.load("EXAMPREP"),
            upload_key=config.env_str("EXAMPREP_UPLOAD_KEY"),
        )
