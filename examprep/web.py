"""The pages, the player's routes (``play_web``) and the importer's (``api``).

The read pages here write nothing; the routes that change data are all POST, behind
``guard.same_origin``. Sign-in is not decided yet (plan question 1), so every page shows the first
user's progress, the one the TypeScript app's "local" user becomes. Pages, style and icons live
under ``/design`` and ``/static`` and never under ``/assets`` or ``/icon``, which the old service
worker still caches; ``/sw.js`` serves the script that removes that worker.
"""

from __future__ import annotations

import logging
import random
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fieldkit import api as phone_api  # type: ignore[import-untyped,import-not-found]
from fieldkit import (  # type: ignore[import-untyped,import-not-found]
    clients,
    design,
    guard,
    metrics,
    pages,
)
from fieldkit.db import DB  # type: ignore[import-untyped,import-not-found]
from markupsafe import Markup
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import api, phone, play, play_web, review_web, rules, store, views, words
from .config import Settings
from .db import open_db
from .md import md
from .sanitize import sanitize

HERE = Path(__file__).parent
log = logging.getLogger("examprep")
USER_ID = 1  # the seeded local user, which the first sign-in takes over
EXAM_CODE = re.compile(r"[a-z0-9-]{2,40}")


def create_app(  # pylint: disable=too-many-locals,too-many-arguments  # one local per route
    s: Settings,
    opened: DB | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
    rng: random.Random | None = None,
    new_id: Callable[[], str] | None = None,
) -> FastAPI:
    """The app over the file at ``s.db_path`` (or the database given). ``clock``, ``rng`` and
    ``new_id`` are the time, the dice and the session ids, replaced only by tests."""
    db = opened or open_db(s.db_path)
    now = clock or (lambda: datetime.now(UTC))
    app = FastAPI(title="examprep", docs_url=None, redoc_url=None)
    app.state.db = db
    # Never open: with nothing configured only localhost answers, as before the shared guard.
    hosts = guard.allowed_hosts(s.allowed_hosts, s.common.public_url) or frozenset()
    # The earlier app's probe path answers under any Host too, like /health.
    open_paths = (*guard.OPEN_PATHS, "/api/health")
    app.add_middleware(guard.HostGuard, hosts=hosts, open_paths=open_paths)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    design.mount(app)
    tpl = Jinja2Templates(directory=HERE / "templates")
    tpl.env.filters["bank_html"] = lambda html, exam: Markup(sanitize(html, exam))
    tpl.env.filters["markdown"] = lambda text: Markup(md(text))
    tpl.env.filters["topic"] = views.short_topic
    tabs = [("exams", words.TITLES["exams"], "/")]
    pages.register(tpl.env, "examprep", tabs, tz=s.common.timezone)
    version = s.common.version
    tpl.env.globals["sign_out_url"] = s.sign_out_url
    tpl.env.globals["w"] = words

    def page(request: Request, name: str, nav: str, status: int = 200, **ctx: Any):
        base = {"nav": nav, "version": version, "exam": None, "status": status}
        if code := ctx.get("exam"):
            base["tabs"] = tabs + [
                ("exam", code.upper(), f"/x/{code}"),
                ("browse", words.TITLES["questions"], f"/x/{code}/browse"),
            ]
        return tpl.TemplateResponse(request, name, base | ctx, status_code=status)

    def load(code: str) -> tuple[dict[str, Any], dict[str, Any]]:
        b = store.bank(db, code) if EXAM_CODE.fullmatch(code) else None
        if b is None:
            raise pages.not_found("No exam has that code.", words.ALL_EXAMS, "/")
        return b, store.state(db, USER_ID, code)

    # Before the handler below, so a browser's 404 gets the shared page; the rest stays its own.
    pages.errors(app, tpl, home_label=words.ALL_EXAMS, version=version)

    @app.exception_handler(StarletteHTTPException)
    async def _problem(request: Request, exc: StarletteHTTPException):
        what = exc.detail if exc.status_code < 500 else "The page could not be shown."
        return page(request, "error.html", "", exc.status_code, what=what)

    @app.exception_handler(Exception)
    async def _broken(request: Request, _exc: Exception):
        # shortcut: the cause goes to the server log only; a page never shows a stack trace
        if request.url.path.startswith(phone_api.PREFIX + "/"):
            return phone_api.problem(500, "The request could not be answered.")
        return page(request, "error.html", "", 500, what="The page could not be shown.")

    @app.get("/health")
    @app.get("/api/health")  # the earlier app's path, so its probes keep passing
    def _health() -> dict:
        return metrics.health(version)

    warned: list[bool] = []

    @app.get(
        "/metrics", response_class=PlainTextResponse
    )  # open like /health: scraped by pod IP
    def _metrics() -> str:
        info = metrics.Family([({"version": version}, 1)])
        try:
            figures = store.gauges(db)
        except (sqlite3.Error, ValueError) as exc:
            if not warned:  # once, and the type only: never row contents
                warned.append(True)
                log.warning(
                    "metrics: the database read failed (%s)", type(exc).__name__
                )
            figures = {}
        # no last-success gauge: nothing here runs on a schedule
        return metrics.render(
            "examprep", None, {"info": info, **figures, **clients.gauges()}
        )

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "exams.html", "exams", exams=store.exams(db))

    @app.get("/x/{code}", response_class=HTMLResponse)
    def exam_page(request: Request, code: str):
        b, st = load(code)
        v = views.exam_page(b, st, s.common.timezone, now())
        start = {
            "count": play.default_count(b, v["stats"]),
            "minutes": b["exam"]["settings"]["minutes"],
        }
        return page(request, "exam.html", "exam", exam=code, v=v, start=start)

    @app.get("/x/{code}/browse", response_class=HTMLResponse)
    def browse(
        request: Request,
        code: str,
        filt: str = Query("all", alias="filter"),
        q: str = "",
    ):
        b, st = load(code)
        shown = filt if filt in views.FILTERS else "all"
        return page(
            request,
            "browse.html",
            "browse",
            exam=code,
            title=b["exam"]["title"],
            rows=views.browse(b, st, shown, q),
            total=len(b["questions"]),
            filters=[(k, words.FILTER_LABELS[k]) for k in views.FILTERS if k != "all"],
            f={"filter": shown, "q": q},
        )

    @app.get("/x/{code}/q/{qid}", response_class=HTMLResponse)
    def one_question(request: Request, code: str, qid: str):
        b, st = load(code)
        qs = b["questions"]
        at = next((i for i, x in enumerate(qs) if x["id"] == qid), None)
        if at is None:
            raise pages.not_found(
                "No question has that id in this exam.",
                words.TITLES["questions"],
                f"/x/{code}/browse",
            )
        q = qs[at]
        v = views.question(q, st)
        want = (v["want"] or "").split(rules.SEP) if rules.is_interactive(q) else []
        return page(
            request,
            "question.html",
            "browse",
            exam=code,
            q=q,
            v=v,
            want=want,
            interactive=(
                q["enrichment"]["interactive"] if rules.is_interactive(q) else None
            ),
            explanation=(q.get("enrichment") or {}).get("explanation"),
            review=(q.get("enrichment") or {}).get("review"),
            back=f"/x/{code}/q/{qid}",
            before=qs[at - 1] if at else None,
            after=qs[at + 1] if at + 1 < len(qs) else None,
        )

    @app.get("/img/{code}/{name}")
    def image(code: str, name: str):
        img = store.image(db, code, name)
        if img is None:
            raise HTTPException(404, "No image has that name.")
        mime, data = img
        return Response(
            data,
            media_type=mime,
            headers={
                "x-content-type-options": "nosniff",
                "cache-control": "private, max-age=86400",
            },
        )

    @app.get("/sw.js")
    def _sw() -> Response:
        # The old app's worker re-reads this address; the script removes the worker and its caches.
        return Response(
            (HERE / "sw.js").read_text(encoding="utf-8"),
            media_type="text/javascript",
            headers={"cache-control": "no-cache", "x-content-type-options": "nosniff"},
        )

    new = new_id or play_web.new_session_id
    env = play_web.Env(db, now, rng, new, page)
    play_web.mount(app, env)
    review_web.mount(app, env)
    api.mount(app, db, s.upload_key, now)
    phone.install(app, env, version, s.common.timezone)
    # The shared device routes (a phone registers; no push is sent), behind the cross-site rule
    # like every other write, and the shared notification history.
    devices = APIRouter(dependencies=[Depends(guard.same_origin)])
    phone_api.devices(devices, db)
    app.include_router(devices)
    phone_api.notifications(app, db)
    # after the app's own handlers, so the phone's routes get its error shape
    phone_api.errors(app)
    return app
