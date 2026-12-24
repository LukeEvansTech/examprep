"""The importer's two routes: ``PUT /api/exams/{code}`` and ``PUT /api/exams/{code}/images/{name}``.

Port of ``server/app.ts``: same Bearer key, same status codes and bodies. They do not carry the
same-origin check of the browser routes: the key is the credential, and a browser holds none. The
host check of ``fieldkit.guard.HostGuard`` still applies.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fieldkit.db import DB  # type: ignore[import-untyped,import-not-found]

from . import play, store

EXAM_CODE = re.compile(r"[a-z0-9-]{2,40}")
IMAGE_NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}\.(png|jpe?g|gif|webp)", re.IGNORECASE)
_BEARER = re.compile(r"^Bearer ")
log = logging.getLogger("examprep")


def sniff_image(b: bytes) -> str | None:
    """The image type the bytes say they are. The stored type comes from here, never from the
    uploader, so nothing but a real raster image is ever served from ``/img``."""
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if b.startswith(b"GIF8"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return None


def key_matches(request: Request, key: str) -> bool:
    """The ``Authorization`` header, minus a leading ``Bearer ``, equals the upload key. With no
    key set every upload is refused."""
    got = _BEARER.sub("", request.headers.get("authorization", "")).encode()
    return bool(key) and hmac.compare_digest(got, key.encode())


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _question_ok(q: Any) -> bool:
    """A live exam must still be gradable before the next upload can replace it."""
    if not isinstance(q, dict) or not isinstance(q.get("choices"), list):
        return False
    letters = [c.get("letter") for c in q["choices"] if isinstance(c, dict)]
    return (
        isinstance(q.get("id"), str)
        and isinstance(q.get("number"), int)
        and isinstance(q.get("kind"), str)
        and isinstance(q.get("resolved"), dict)
        and {"answer", "items", "disputed"} <= q["resolved"].keys()
        and all(isinstance(letter, str) and len(letter) == 1 for letter in letters)
        and len(set(letters)) == len(q["choices"])
    )


def payload_ok(code: str, p: Any) -> bool:
    exam = p.get("exam") if isinstance(p, dict) else None
    return (
        EXAM_CODE.fullmatch(code) is not None
        and isinstance(exam, dict)
        and exam.get("code") == code
        and isinstance(p.get("questions"), list)
        and isinstance(p.get("importedAt"), str)
        and all(_question_ok(q) for q in p["questions"])
    )


def save_bank(
    db: DB,
    p: dict[str, Any],
    clock: Callable[[], datetime],
    check: Callable[[sqlite3.Connection], None] | None = None,
) -> dict[str, int]:
    """Import a bank whose shape ``payload_ok`` accepted, in one transaction. ``check`` runs
    before the commit; what it raises rolls the import back."""
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        now = clock()
        play.preserve_results(c, p, now)
        done = store.import_bank(c, p, play.stamp(now))
        if check:
            check(c)
        return done


def save_image(db: DB, code: str, name: str, mime: str, data: bytes) -> None:
    """Store one image whose name and type the caller checked."""
    with db.tx() as c:
        store.put_image(c, code, name, mime, data)


def mount(app: FastAPI, db: DB, key: str, clock: Callable[[], datetime]) -> None:
    """Add the two routes."""

    @app.put("/api/exams/{code}")
    async def put_bank(request: Request, code: str):
        if not key_matches(request, key):
            return _error(401, "unauthorised")
        try:
            p = json.loads(await request.body())
        except ValueError:
            p = None  # the TypeScript answers 500 here; a bad body is the sender's fault
        if not payload_ok(code, p):
            return _error(400, "bad payload")

        try:
            return await asyncio.to_thread(save_bank, db, p, clock)
        except store.OverrideConflict as exc:
            return _error(409, str(exc))
        except store.ConflictingQuestion:
            return _error(400, "bad payload")
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("bank import failed and was rolled back")
            return _error(500, "import failed")

    @app.put("/api/exams/{code}/images/{name}")
    async def put_image(request: Request, code: str, name: str):
        if not key_matches(request, key):
            return _error(401, "unauthorised")
        if EXAM_CODE.fullmatch(code) is None or IMAGE_NAME.fullmatch(name) is None:
            return _error(400, "bad name")
        data = await request.body()
        mime = sniff_image(data)
        if mime is None:
            return _error(415, "not a PNG, JPEG, GIF or WebP image")

        await asyncio.to_thread(save_image, db, code, name, mime, data)
        return {"ok": True}
