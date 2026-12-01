"""The read pages. Nothing here writes to the database.

Sign-in is not decided yet (plan question 1), so every page shows the first user's progress, the
one the TypeScript app's "local" user becomes. Pages, style and icons live under ``/design`` and
``/static`` and never under ``/assets`` or ``/icon``, which the old service worker still caches.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fieldkit import design, metrics  # type: ignore[import-untyped,import-not-found]
from fieldkit.db import DB  # type: ignore[import-untyped,import-not-found]
from markupsafe import Markup
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import rules, store, views
from .config import Settings
from .db import open_db
from .md import md
from .sanitize import sanitize

HERE = Path(__file__).parent
USER_ID = 1  # the seeded local user, which the first sign-in takes over
EXAM_CODE = re.compile(r"^[a-z0-9-]{2,40}$")


def create_app(  # pylint: disable=too-many-locals  # one local per route
    s: Settings, opened: DB | None = None
) -> FastAPI:
    """The app over the file at ``s.db_path`` (or the database given)."""
    db = opened or open_db(s.db_path)
    app = FastAPI(title="examprep", docs_url=None, redoc_url=None)
    app.state.db = db
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    design.mount(app)
    tpl = Jinja2Templates(directory=HERE / "templates")
    tpl.env.filters["bank_html"] = lambda html, exam: Markup(sanitize(html, exam))
    tpl.env.filters["markdown"] = lambda text: Markup(md(text))
    tpl.env.filters["topic"] = views.short_topic
    version = s.common.version

    def page(request: Request, name: str, nav: str, status: int = 200, **ctx: Any):
        base = {"nav": nav, "version": version, "exam": None, "status": status}
        return tpl.TemplateResponse(request, name, base | ctx, status_code=status)

    def load(code: str) -> tuple[dict[str, Any], dict[str, Any]]:
        b = store.bank(db, code) if EXAM_CODE.match(code) else None
        if b is None:
            raise HTTPException(404, "No exam has that code.")
        return b, store.state(db, USER_ID, code)

    @app.exception_handler(StarletteHTTPException)
    async def _missing(request: Request, exc: StarletteHTTPException):
        what = exc.detail if exc.status_code == 404 else "The page could not be shown."
        return page(request, "error.html", "", exc.status_code, what=what)

    @app.exception_handler(Exception)
    async def _broken(request: Request, _exc: Exception):
        # shortcut: the cause goes to the server log only; a page never shows a stack trace
        return page(request, "error.html", "", 500, what="The page could not be shown.")

    @app.get("/health")
    def _health() -> dict:
        return metrics.health(version)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "exams.html", "exams", exams=store.exams(db))

    @app.get("/x/{code}", response_class=HTMLResponse)
    def exam_page(request: Request, code: str):
        b, st = load(code)
        return page(
            request,
            "exam.html",
            "exam",
            exam=code,
            v=views.exam_page(b, st, s.common.timezone),
        )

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
            filters=views.FILTERS,
            f={"filter": shown, "q": q},
        )

    @app.get("/x/{code}/q/{qid}", response_class=HTMLResponse)
    def one_question(request: Request, code: str, qid: str):
        b, st = load(code)
        qs = b["questions"]
        at = next((i for i, x in enumerate(qs) if x["id"] == qid), None)
        if at is None:
            raise HTTPException(404, "No question has that id in this exam.")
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

    return app
