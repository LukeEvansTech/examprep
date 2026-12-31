"""The question banks' own page: upload a bank and its images from a browser, and remove an exam.

The same import as the importer's keyed route (``api.save_bank``), for a person behind the sign-in in
front of the pages, so these routes carry no key. A bank from a file somebody picked gets one more
check: every page of the exam is built before the import commits, so a file the pages could not
show changes nothing. Every write is a POST behind ``guard.same_origin``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fieldkit import guard, pages  # type: ignore[import-untyped,import-not-found]
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile

from . import api, offline, play, play_web, rules, store, views, words
from .phone_shapes import _exam, _question, _review_item

MAX_UPLOAD = 64 * 1024 * 1024  # one post, every file in it
MAX_BANK = 8 * 1024 * 1024  # parsing a bank takes many times its size in memory
MAX_IMAGE = 8 * 1024 * 1024  # each is held whole; words.py names it


class Unusable(ValueError):
    """A bank whose pages cannot be built; the text names the first part that fails."""


@asynccontextmanager
async def _files(request: Request) -> AsyncIterator[FormData]:
    """The posted form, refused by its declared length before any of it is read."""
    size = request.headers.get("content-length", "")
    if not size.isdigit():
        raise HTTPException(411, words.UPLOAD_NO_LENGTH)
    if int(size) > MAX_UPLOAD:
        raise HTTPException(413, words.UPLOAD_TOO_LARGE)
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(415, "A file upload is expected.")
    async with request.form() as form:
        yield form


def _picked(form: FormData, name: str) -> list[UploadFile]:
    """The files chosen in a field; a browser posts an empty nameless part for none."""
    return [f for f in form.getlist(name) if isinstance(f, UploadFile) and f.filename]


def check_pages(c: sqlite3.Connection, code: str, env: play_web.Env, tz: str) -> None:
    """Build what the phone and the question list show from the bank just written, with the values
    only a template, a start or an answer reads, and raise ``Unusable`` at the first part that fails.
    """
    rd = store.Conn(c)
    bank = store.bank(rd, code)
    assert bank is not None  # written on this connection a moment ago
    st = store.state(rd, play_web.USER_ID, code)
    where = words.BANK_DETAILS
    try:
        _exam(bank, st, tz, env.clock())
        timedelta(minutes=bank["exam"]["settings"]["minutes"])
        for q in bank["questions"]:
            where = words.counted_question(q["number"])
            views.browse({**bank, "questions": [q]}, st, "all", "x")
            sum(v["percent"] for v in q["votes"])
            "".join([*(q.get("images") or []), q.get("suggestedImage") or ""])
            _question(code, bank, st, q["id"])
            if rules.is_interactive(q):  # an answer is kept as its options joined
                for item in q["enrichment"]["interactive"]["items"]:
                    play.SEP.join(item["options"])
            if rules.needs_review(q, st):
                _review_item(code, q, "")
            elif rules.playable(q, st):
                one = {**bank, "questions": [q]}
                offline.questions_kept(
                    play.Ctx(c, play_web.USER_ID, code, one, st, env.clock())
                )
    except (LookupError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        raise Unusable(words.bank_unusable(where, str(exc))) from exc


def missing_images(c: store.Reader, bank: dict[str, Any]) -> list[str]:
    """The images the bank's questions name that have not been uploaded."""
    named = {
        n
        for q in bank["questions"]
        for n in [*(q.get("images") or []), q.get("suggestedImage")]
        if n
    }
    have = {
        r["name"]
        for r in c.all("SELECT name FROM images WHERE exam = ?", bank["exam"]["code"])
    }
    return sorted(named - have)


def mount(app: FastAPI, env: play_web.Env, tz: str) -> None:
    """Add the routes to ``app``."""
    ok = [Depends(guard.same_origin)]
    db = env.db

    def show(request: Request, status: int = 200, **ctx: Any) -> HTMLResponse:
        images = {
            r["exam"]: r["n"]
            for r in db.all("SELECT exam, COUNT(*) n FROM images GROUP BY exam")
        }
        rows = [{**e, "images": images.get(e["code"], 0)} for e in store.exams(db)]
        return env.page(  # type: ignore[return-value]
            request,
            "banks.html",
            "exams",
            status,
            exams=rows,
            choices=[(e["code"], e["code"].upper()) for e in rows],
            **ctx,
        )

    def known(code: str) -> dict[str, Any]:
        bank = store.bank(db, code) if api.EXAM_CODE.fullmatch(code) else None
        if bank is None:
            raise pages.not_found(
                "No exam has that code.", words.MANAGE_BANKS, "/banks"
            )
        return bank

    @app.get("/banks", response_class=HTMLResponse)
    def banks(request: Request):
        return show(request)

    def save(raw: bytes) -> tuple[int, dict[str, Any]]:
        try:
            p = json.loads(raw)
        except (ValueError, RecursionError):
            return 400, {"error": words.BANK_NOT_JSON}
        exam = p.get("exam") if isinstance(p, dict) else None
        code = exam.get("code") if isinstance(exam, dict) else None
        if not isinstance(code, str) or not api.payload_ok(code, p):
            return 400, {"error": words.BANK_WRONG_SHAPE}
        try:
            done = api.save_bank(
                db, p, env.clock, lambda c: check_pages(c, code, env, tz)
            )
        except (Unusable, store.OverrideConflict) as exc:
            return 409 if isinstance(exc, store.OverrideConflict) else 400, {
                "error": str(exc)
            }
        except store.ConflictingQuestion:
            return 400, {"error": words.BANK_CONFLICT}
        except (
            sqlite3.IntegrityError,
            sqlite3.ProgrammingError,  # a value SQLite cannot hold
            LookupError,
            TypeError,
            AttributeError,
            ValueError,  # text that is not Unicode
            OverflowError,
            RecursionError,
        ):
            return 400, {"error": words.BANK_WRONG_SHAPE}
        return 200, {
            "said": words.bank_saved(code, done),
            "missing": words.images_missing(missing_images(db, known(code))),
        }

    @app.post("/banks", response_class=HTMLResponse, dependencies=ok)
    async def upload(request: Request):
        async with _files(request) as form:
            files = _picked(form, "bank")
            if not files:
                raise HTTPException(400, words.NO_FILE)
            raw = await files[0].read(MAX_BANK + 1)
        if len(raw) > MAX_BANK:
            raise HTTPException(413, words.UPLOAD_TOO_LARGE)
        status, said = await run_in_threadpool(save, raw)
        return await run_in_threadpool(lambda: show(request, status, **said))

    @app.post("/banks/images", response_class=HTMLResponse, dependencies=ok)
    async def upload_images(request: Request):
        saved, refused, too_large = 0, [], []
        async with _files(request) as form:
            code = str(form.get("exam", ""))
            await run_in_threadpool(known, code)
            files = _picked(form, "images")
            if not files:
                raise HTTPException(400, words.NO_FILE)
            for f in files:  # one at a time: a bank can have hundreds
                name = (f.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
                data = await f.read(MAX_IMAGE + 1)
                if len(data) > MAX_IMAGE:
                    too_large.append(name)
                    continue
                mime = api.sniff_image(data)
                if mime is None or api.IMAGE_NAME.fullmatch(name) is None:
                    refused.append(name)
                    continue
                await run_in_threadpool(api.save_image, db, code, name, mime, data)
                saved += 1

        def answer() -> HTMLResponse:
            errors = [words.images_refused(refused)] if refused else []
            if too_large:
                errors.append(words.images_too_large(too_large))
            return show(
                request,
                200 if saved else 400,
                said=words.images_saved(code, saved) if saved else None,
                error=" ".join(errors) or None,
                missing=words.images_missing(missing_images(db, known(code))),
            )

        return await run_in_threadpool(answer)

    @app.post("/banks/{code}/remove", dependencies=ok)
    async def remove(request: Request, code: str):
        """Asked first. The confirmation carries a mark of the exam and the progress it named;
        when either has changed since, nothing is removed and it is asked again."""
        f = await play_web.read_form(request)

        def work(ctx: Any) -> str | play_web.Page:
            mark = store.removal_mark(ctx.c, ctx.bank, ctx.state)
            if f.get("confirmed") == "1" and f.get("mark") == mark:
                store.remove_exam(ctx.c, code)
                return "/banks"
            answers = len(ctx.state["answers"])
            return "confirm.html", {
                "message": words.remove_prompt(
                    code,
                    len(ctx.bank["questions"]),
                    answers,
                    again=f.get("confirmed") == "1",
                ),
                "action": f"/banks/{code}/remove",
                "yes": words.REMOVE_EXAM,
                "fields": {"confirmed": "1", "mark": mark},
                "back": "/banks",
            }

        out = await run_in_threadpool(play_web.run_tx, env, code, work)
        if isinstance(out, str):
            return RedirectResponse(out, status_code=303)
        return env.page(request, out[0], "exams", **out[1])
