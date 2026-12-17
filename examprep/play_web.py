"""The routes that change something for a person: start and play a session, flag, note, override.

Every route is a POST (or the player's own GET), behind ``guard.same_origin``, and does its
whole read-modify-write inside one ``BEGIN IMMEDIATE`` transaction on one connection, so two taps
at once queue up instead of one wiping out the other. Forms are plain urlencoded posts answered
with a redirect: the repo does not serve or vendor htmx (fieldkit v0.5.0 has none), and no CDN
link is added.
"""

from __future__ import annotations

import random
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fieldkit import guard, pages  # type: ignore[import-untyped,import-not-found]
from fieldkit.db import (  # type: ignore[import-untyped,import-not-found]
    DB,
    matches_fingerprint,
)
from starlette.concurrency import run_in_threadpool

from . import play, rules, store, views, words

USER_ID = 1  # the seeded local user, which the first sign-in takes over
EXAM_CODE = re.compile(r"[a-z0-9-]{2,40}")
MAX_FORM = 65536
STARTS = {
    "exam": ("exam", ""),
    "study": ("study", ""),
    "study-number": ("study", "number"),
    "srs": ("srs", ""),
    "weak": ("weak", ""),
}
Page = tuple[str, dict[str, Any]]  # a template and what it shows
Work = Callable[[play.Ctx], str | Page]


@dataclass
class Env:
    """What the routes need that tests replace: the clock, the dice and the session ids."""

    db: DB
    clock: Callable[[], datetime]
    rng: random.Random | None
    new_id: Callable[[], str]
    page: Callable[..., Response]


async def read_form(request: Request) -> dict[str, str]:
    """A urlencoded body as a dict (the last value of a repeated name). A browser posts every line
    break as CRLF; the app stores and compares LF, as the TypeScript's DOM values were.
    """
    if not request.headers.get("content-type", "").startswith(
        "application/x-www-form-urlencoded"
    ):
        raise HTTPException(415, "A form post is expected.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM:
            raise HTTPException(413, "That form is too large.")
    return {
        k: v[-1].replace("\r\n", "\n")
        for k, v in parse_qs(
            body.decode("utf-8", "replace"), keep_blank_values=True
        ).items()
    }


def _int(text: str | None, default: int, low: int, high: int) -> int:
    """A whole number from a form field, or the default when it is not one in range."""
    try:
        n = int((text or "").strip())
    except ValueError:
        return default
    return n if low <= n <= high else default


def back_url(f: dict[str, str], code: str, qid: str) -> str:
    """Where to go after a flag, note or override: the page it was posted from, if that is one of
    this exam's own paths (never an address a form could point elsewhere), else the question.
    """
    back = f.get("back", "")
    if (
        re.fullmatch(rf"/x/{re.escape(code)}/[A-Za-z0-9/_.%-]*", back)
        and "//" not in back
    ):
        return back
    return f"/x/{code}/q/{qid}"


def _item(f: dict[str, str]) -> tuple[int, int] | None:
    m = re.fullmatch(r"([0-9]{1,3})\.([0-9]{1,3})", f.get("opt", ""))
    return (int(m[1]), int(m[2])) if m else None


def run_tx[T](env: Env, code: str, work: Callable[[play.Ctx], T]) -> T:
    """Run ``work`` on the exam's bank and the person's state in one ``BEGIN IMMEDIATE``
    transaction and return what it returns; an unknown exam is a 404."""
    with env.db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        rd = store.Conn(c)
        b = store.bank(rd, code) if EXAM_CODE.fullmatch(code) else None
        if b is None:
            raise pages.not_found("No exam has that code.", words.ALL_EXAMS, "/")
        st = store.state(rd, USER_ID, code)
        return work(play.Ctx(c, USER_ID, code, b, st, env.clock()))


def move(
    ctx: play.Ctx,
    sid: str,
    seen: str | None,
    step: Callable[[play.Ctx, play.Session], play.Session | None],
) -> str:
    """One move in the open session, checked and saved in the caller's transaction. ``seen`` is
    the ``play.version`` the move was made on. Legacy forms may omit it until a bank import
    changes a question in this session. Returns ``none`` (no session), ``other`` (another session
    open), ``over`` (finished, or past its deadline and finished now), ``stale``, ``refused``
    (the step changes nothing) or ``done``."""
    s = play.saved(ctx)
    if s is None:
        return "none"
    if s["id"] != sid:
        return "other"
    if play.expire(ctx, s) is not None or s.get("finished"):
        return "over"
    if (seen is not None or s.get("bankRevision")) and not matches_fingerprint(
        ctx.c, seen, play.version(s)
    ):
        return "stale"
    new = step(ctx, s)
    if new is None:
        return "refused"
    play.save(ctx, new)
    return "done"


def begin(  # pylint: disable=too-many-arguments
    ctx: play.Ctx,
    env: Env,
    start: str,
    *,
    count: int | None,
    minutes: int | None,
    topic: str,
    expect: str | None,
) -> tuple[str, play.Session | None]:
    """Start a session the way the exam page's form does. ``expect`` is the id of the open
    session the person agreed to abandon. Returns ``("ask", open session)`` when an unfinished
    session other than that one is open (nothing written but an expiry), ``("none", None)``
    when no questions match, else ``("started", session)``."""
    mode, order = STARTS[start]
    cur = play.saved(ctx)
    if cur is not None:  # an exam past its deadline ends; it is not abandoned
        ended = play.expire(ctx, cur)
        if ended is not None:
            cur = ended
            ctx.reload()  # its answers are written; the new picks must see them
    if cur is not None and not cur.get("finished") and expect != cur["id"]:
        return "ask", cur
    st = rules.stats(ctx.bank["questions"], ctx.state, ctx.now)
    s = play.start(
        ctx,
        mode,
        count=count or play.default_count(ctx.bank, st),
        minutes=minutes or ctx.bank["exam"]["settings"]["minutes"],
        topic=topic,
        order=order,
        session_id=env.new_id(),
        rng=env.rng,
    )
    return ("none", None) if s is None else ("started", s)


def make_transact(env: Env) -> Callable[[Request, str, Work], Awaitable[Response]]:
    """``transact(request, code, work)``: run ``work`` on the exam's bank and the person's state in
    one write transaction. It returns a path (a redirect) or a template and what it shows.
    """

    async def transact(request: Request, code: str, work: Work) -> Response:
        out = await run_in_threadpool(run_tx, env, code, work)
        if isinstance(out, str):
            return RedirectResponse(out, status_code=303)
        return env.page(request, out[0], "exam", exam=code, **out[1])

    return transact


def mount(  # pylint: disable=too-many-locals,too-many-statements
    app: FastAPI, env: Env
) -> None:
    """Add the routes to ``app``."""
    ok = [Depends(guard.same_origin)]
    transact = make_transact(env)

    async def act(
        request: Request,
        code: str,
        f: dict[str, str],
        step: Callable[[play.Ctx, play.Session], Any],
    ) -> Response:
        """One move in the open session: expire it if due, otherwise apply ``step``."""
        go_play = f"/x/{code}/play"
        sid, seen = f.get("sid", ""), f.get("seen", "")

        def work(ctx: play.Ctx) -> str:
            # a page for another session, or an older copy of this one: nothing is done
            done = move(ctx, sid, seen or None, step)
            return f"/x/{code}" if done == "none" else go_play

        return await transact(request, code, work)

    @app.post("/x/{code}/start", dependencies=ok)
    async def start(request: Request, code: str):
        f = await read_form(request)

        def work(ctx: play.Ctx) -> str | Page:
            if f.get("start", "") not in STARTS:
                raise HTTPException(400, "That is not a way to start.")
            # The confirmation names the session it abandons; if another tab has started a
            # newer one since, ask again about that one and write nothing.
            got, _s = begin(
                ctx,
                env,
                f["start"],
                count=_int(f.get("count"), 0, 1, 10000) or None,
                minutes=_int(f.get("minutes"), 0, 1, 10080) or None,
                topic=f.get("topic", ""),
                expect=f.get("expect") if f.get("confirmed") == "1" else None,
            )
            if got == "ask":
                return (
                    "confirm.html",
                    {
                        "message": words.ABANDON,
                        "action": f"/x/{code}/start",
                        "yes": words.ABANDON_YES,
                        "fields": {
                            **f,
                            "confirmed": "1",
                            "expect": (_s or {}).get("id", ""),
                        },
                    },
                )
            if got == "none":
                # an answer, not a raise: a raise would roll back the expiry above
                return "error.html", {"status": 422, "what": words.NO_MATCH}
            return f"/x/{code}/play"

        return await transact(request, code, work)

    @app.get("/x/{code}/play", dependencies=ok)
    async def player(request: Request, code: str):

        def work(ctx: play.Ctx) -> str | Page:
            s = play.saved(ctx)
            if s is None:
                return f"/x/{code}"
            s = play.expire(ctx, s) or s
            if s.get("finished"):
                result = play.results(ctx, s)
                live = {r["id"] for r in result["rows"] if play.can_open(ctx, r)}
                return "results.html", {"r": result, "live": live}
            return "play.html", player_view(ctx, s)

        return await transact(request, code, work)

    @app.post("/x/{code}/play/pick", dependencies=ok)
    async def pick(request: Request, code: str):
        f = await read_form(request)
        return await act(
            request,
            code,
            f,
            lambda ctx, s: play.pick(
                ctx, s, f.get("qid", ""), f.get("pick", ""), _item(f)
            ),
        )

    @app.post("/x/{code}/play/show", dependencies=ok)
    async def show(request: Request, code: str):
        f = await read_form(request)
        return await act(
            request,
            code,
            f,
            lambda ctx, s: play.show(ctx, s, f.get("qid", "")),
        )

    @app.post("/x/{code}/play/mark", dependencies=ok)
    async def mark(request: Request, code: str):
        f = await read_form(request)
        return await act(
            request,
            code,
            f,
            lambda ctx, s: play.mark(ctx, s, f.get("qid", "")),
        )

    @app.post("/x/{code}/play/go", dependencies=ok)
    async def go(request: Request, code: str):
        f = await read_form(request)
        to = _int(f.get("to"), -1, 0, 100000)
        return await act(
            request,
            code,
            f,
            lambda ctx, s: None if to < 0 else play.go(ctx, s, to),
        )

    @app.post("/x/{code}/play/finish", dependencies=ok)
    async def finish(request: Request, code: str):
        f = await read_form(request)

        def work(ctx: play.Ctx) -> str | Page:
            asked: list[str] = []

            def step(ctx: play.Ctx, s: play.Session) -> play.Session | None:
                left = sum(1 for i in s["ids"] if not s["given"].get(i))
                prompt = words.finish_prompt(left) if s["mode"] == "exam" else None
                if prompt and f.get("confirmed") != "1":
                    asked.append(prompt)
                    return None
                return play.finish(ctx, s, ctx.now)

            seen = f.get("seen", "")
            if move(ctx, f.get("sid", ""), seen or None, step) == "none":
                return f"/x/{code}"
            if asked:
                return (
                    "confirm.html",
                    {
                        "message": asked[0],
                        "action": f"/x/{code}/play/finish",
                        "yes": words.FINISH_YES,
                        "fields": {
                            "confirmed": "1",
                            "sid": f.get("sid", ""),
                            "seen": seen,
                        },
                    },
                )
            return f"/x/{code}/play"

        return await transact(request, code, work)

    @app.post("/x/{code}/play/done", dependencies=ok)
    async def done(request: Request, code: str):
        f = await read_form(request)

        def work(ctx: play.Ctx) -> str:
            s = play.saved(ctx)
            # Done on the results, or Back from a session whose questions are all gone (as the
            # TypeScript's done() does): the stored session is emptied.
            if (
                s is not None
                and s["id"] == f.get("sid")
                and (s.get("finished") or not play.questions(ctx, s))
            ):
                play.clear(ctx)
            return f"/x/{code}"

        return await transact(request, code, work)

    def question_action(
        code: str, qid: str, f: dict[str, str], request: Request, change: Callable
    ):

        def work(ctx: play.Ctx) -> str:
            q = ctx.by_id.get(qid)
            if q is None:
                raise pages.not_found(
                    "No question has that id in this exam.",
                    words.TITLES["questions"],
                    f"/x/{code}/browse",
                )
            change(ctx, q)
            return back_url(f, code, qid)

        return transact(request, code, work)

    @app.post("/x/{code}/q/{qid}/flag", dependencies=ok)
    async def flag(request: Request, code: str, qid: str):
        f = await read_form(request)
        return await question_action(
            code,
            qid,
            f,
            request,
            lambda ctx, _q: play.toggle_flag(ctx, qid, f.get("to", "")),
        )

    @app.post("/x/{code}/q/{qid}/note", dependencies=ok)
    async def note(request: Request, code: str, qid: str):
        f = await read_form(request)
        text = f.get("text", "")
        return await question_action(
            code, qid, f, request, lambda ctx, _q: play.save_note(ctx, qid, text)
        )

    @app.post("/x/{code}/q/{qid}/override", dependencies=ok)
    async def override(request: Request, code: str, qid: str):
        f = await read_form(request)

        def change(ctx: play.Ctx, q: dict[str, Any]) -> None:
            if rules.is_interactive(q):
                raise HTTPException(
                    400, "A hotspot or drag-drop answer has no override."
                )
            if not store.current_question(ctx.c, q, f.get("question_revision")):
                raise HTTPException(409, words.QUESTION_CHANGED)
            if "override_seen" in f:
                current = views.question(q, ctx.state)["override"] or ""
                if current != f["override_seen"]:
                    raise HTTPException(409, words.QUESTION_CHANGED)
            if f.get("back") == f"/x/{code}/play":
                s = play.saved(ctx)
                if (
                    s is None
                    or qid in s.get("reveals", {})
                    or not matches_fingerprint(ctx.c, f.get("seen"), play.version(s))
                ):
                    raise HTTPException(
                        409, "The question changed. Reload it before editing."
                    )
            play.save_override(ctx, qid, f.get("answer", ""))

        if f.get("archived") == "1":

            def clear(ctx: play.Ctx) -> str:
                q = store.archived_override(store.Conn(ctx.c), ctx.user_id, code, qid)
                if q is None or f.get("answer") or not f.get("question_revision"):
                    raise HTTPException(409, words.QUESTION_CHANGED)
                change(ctx, q)
                return f"/x/{code}/browse"

            return await transact(request, code, clear)
        return await question_action(code, qid, f, request, change)


def player_view(  # pylint: disable=too-many-locals
    ctx: play.Ctx, s: play.Session
) -> dict[str, Any]:
    qs = play.questions(ctx, s)
    q = qs[s["index"]] if qs else None
    exam = s["mode"] == "exam"
    left_ms = play.remaining_ms(s, ctx.now) if exam else None
    answered = sum(1 for i in s["ids"] if s["given"].get(i))
    view: dict[str, Any] = {
        "sid": s["id"],
        "seen": play.version(s),
        "mode": play.MODE_NAME[s["mode"]],
        "is_exam": exam,
        "index": s["index"],
        "total": len(qs),
        "answered": answered,
        "left_ms": left_ms,
        "left": None if left_ms is None else play.clock_text(left_ms),
        "q": q,
        "grid": [
            {
                "to": i,
                "n": i + 1,
                "here": i == s["index"],
                "done": bool(s["given"].get(x["id"])),
                "marked": x["id"] in s["marked"],
            }
            for i, x in enumerate(qs)
        ],
    }
    if q is None:
        return {"p": view}
    given = s["given"].get(q["id"], "")
    checked = bool(s["checked"].get(q["id"]))
    revealed = not exam and checked
    original = s.get("reveals", {}).get(q["id"]) if revealed else None
    if original:
        q = view["q"] = original["question"]
    state = ctx.state | original if original else ctx.state
    v = views.question(q, state)
    recorded = play.grades(ctx, s).get(q["id"]) if revealed else None
    inter = q["enrichment"]["interactive"] if rules.is_interactive(q) else None
    want = (v["want"] or "").split(rules.SEP) if inter else (v["want"] or "")
    parts = (given.split(rules.SEP) if given else []) if inter else []
    if inter:
        parts += [""] * (len(inter["items"]) - len(parts))
    enrichment = q.get("enrichment") or {}
    view |= {
        "given": given,
        "parts": parts,
        "checked": checked,
        "revealed": revealed,
        "historical": bool(original),
        "marked_here": q["id"] in s["marked"],
        "ok": (
            (recorded["correct"] if recorded else rules.is_correct(q, state, given))
            if revealed and given
            else None
        ),
        "want": want,
        "interactive": inter,
        "multi": q["pick"] > 1,
        "ready": q["pick"] > 1 and not inter and len(given) >= q["pick"],
        "can_next": exam or checked,
        "last": s["index"] == len(qs) - 1,
    }
    return {
        "p": view,
        "q": q,
        "v": v,
        "explanation": enrichment.get("explanation"),
        "review": enrichment.get("review"),
        "back": f"/x/{ctx.code}/play",
        "question_revision": store.question_rev(q),
        "interactive": inter,
    }


def new_session_id() -> str:
    """A session's id."""
    return str(uuid.uuid4())
