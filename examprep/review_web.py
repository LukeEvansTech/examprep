"""The transcription review queue and the reset of an exam's progress.

Port of ``Review.tsx`` (confirm or fix the transcribed answers of a hotspot or drag-drop question
before it counts) and of ``resetProgress`` behind a confirmation page. Every route that writes is
a POST behind ``guard.same_origin`` and runs in one ``transact`` transaction; a refusal is
returned as a page or a redirect, never raised after a write.

What each form is bound to:

* a review names the exam and question (the path) and the fingerprint of the transcription it
  showed (``rev``); if the question's transcription has changed, nothing is written and the page
  shows the current one;
* a reset names the exam (the path) and a ``mark`` of the progress it would delete; if the progress
  changed since the confirmation was drawn (another tab answered), nothing is written and the
  confirmation is asked again about what is there now.
"""

from __future__ import annotations

from typing import Any

import fieldkit.db as fkdb  # type: ignore[import-untyped,import-not-found]
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fieldkit import guard, pages  # type: ignore[import-untyped,import-not-found]

from . import play_web, rules, store, views, words

USER_ID = play_web.USER_ID


def item_choices(q: dict[str, Any]) -> list[str]:
    """What the page starts with (``Review.tsx``): the resolved items, else the ExamTopics ones."""
    inter = q["enrichment"]["interactive"]
    return q["resolved"]["items"] or [i["answer"] for i in inter["items"]]


def _row(qid: str, status: str, items: list[str] | None, at: str) -> dict[str, Any]:
    return {"questionId": qid, "status": status, "items": items, "at": at}


def _chosen(f: dict[str, str], items: list[dict[str, Any]]) -> list[str]:
    """The bank's own option strings for the posted option numbers (a browser changes the line
    breaks of text it posts, so text would not match). An absent or out-of-range number is 400.
    """
    out = []
    for i, it in enumerate(items):
        n = f.get(f"item-{i}", "")
        if not (n.isascii() and n.isdigit() and int(n) < len(it["options"])):
            raise HTTPException(400, "Each item needs one of its own options.")
        out.append(it["options"][int(n)])
    return out


def _view(q: dict[str, Any], rev: str, choices: list[str]) -> dict[str, Any]:
    return {
        "q": q,
        "inter": q["enrichment"]["interactive"],
        "rev": rev,
        "picked": choices,
    }


def record(ctx: Any, q: dict[str, Any], items: list[str] | None) -> None:
    """Write a review of ``q``: the chosen option strings, or ``None`` to keep it out."""
    if items is None:
        store.put_review(ctx.c, USER_ID, _row(q["id"], "unreviewed", None, ctx.at()))
        return
    was = q["resolved"]["items"] or []
    changed = any(v != (was[i] if i < len(was) else None) for i, v in enumerate(items))
    store.put_review(
        ctx.c, USER_ID, _row(q["id"], "reviewed", items if changed else None, ctx.at())
    )


def reset_count(st: dict[str, Any]) -> int:
    """How many answers, cards and results a reset deletes, as the confirmation says."""
    return len(st["answers"]) + len(st["results"]) + len(st["srs"])


def reset_if(ctx: Any, mark: str) -> bool:
    """Reset the exam's progress if it is still what ``mark`` was taken of; True when done."""
    if not fkdb.matches_fingerprint(ctx.c, mark, store.progress_mark(ctx.state)):
        return False
    store.reset_progress(ctx.c, USER_ID, ctx.code, ctx.at())
    return True


def mount(app: FastAPI, env: play_web.Env) -> None:
    """Add the routes to ``app``."""
    db, ok = env.db, [Depends(guard.same_origin)]
    transact = play_web.make_transact(env)

    def queue(code: str) -> tuple[dict[str, Any], dict[str, Any]]:
        b = store.bank(db, code) if play_web.EXAM_CODE.fullmatch(code) else None
        if b is None:
            raise pages.not_found("No exam has that code.", words.ALL_EXAMS, "/")
        return b, store.state(db, USER_ID, code)

    @app.get("/x/{code}/review", response_class=HTMLResponse, dependencies=ok)
    def review_list(request: Request, code: str):
        b, st = queue(code)
        q = request.query_params.get("q", "")
        rows = [r for r in views.browse(b, st, "all", q) if r["needsReview"]]
        return env.page(
            request, "review_list.html", "exam", exam=code, rows=rows, q=q.strip()
        )

    @app.get("/x/{code}/review/{qid}", response_class=HTMLResponse, dependencies=ok)
    def review_one(request: Request, code: str, qid: str):
        b, st = queue(code)
        q = next((x for x in b["questions"] if x["id"] == qid), None)
        if q is None or not rules.is_interactive(q):
            raise pages.not_found(
                "No transcribed question has that id in this exam.",
                words.TITLES["review"],
                f"/x/{code}/review",
            )
        if not rules.needs_review(q, st):
            return RedirectResponse(f"/x/{code}/review", status_code=303)
        rev = store.transcription_rev(db, q)
        return env.page(
            request,
            "review_item.html",
            "exam",
            exam=code,
            **_view(q, rev, item_choices(q)),
        )

    @app.post("/x/{code}/review/{qid}", dependencies=ok)
    async def review_post(request: Request, code: str, qid: str):
        f = await play_web.read_form(request)

        def work(ctx: Any) -> str | play_web.Page:
            q = ctx.by_id.get(qid)
            if q is None or not rules.is_interactive(q):
                raise pages.not_found(
                    "No transcribed question has that id in this exam.",
                    words.TITLES["review"],
                    f"/x/{code}/review",
                )
            if not rules.needs_review(
                q, ctx.state
            ):  # reviewed meanwhile, in another tab
                return f"/x/{code}/review"
            inter = q["enrichment"]["interactive"]
            rev = store.transcription_rev(store.Conn(ctx.c), q)
            # an answer, not a raise: the page shows what is current now
            if not fkdb.matches_fingerprint(ctx.c, f.get("rev"), rev):
                return "review_item.html", {
                    **_view(q, rev, item_choices(q)),
                    "status": 409,
                    "stale": True,
                }
            reject = f.get("action") == "reject"
            record(ctx, q, None if reject else _chosen(f, inter["items"]))
            return f"/x/{code}/review"

        return await transact(request, code, work)

    @app.post("/x/{code}/reset", dependencies=ok)
    async def reset(request: Request, code: str):
        f = await play_web.read_form(request)

        def work(ctx: Any) -> str | play_web.Page:
            mark = store.progress_mark(ctx.state)
            if f.get("confirmed") != "1" or not reset_if(ctx, f.get("mark", "")):
                # it was asked, and the answer is out of date
                again = f.get("confirmed") == "1"
                return "confirm.html", {
                    "message": words.reset_prompt(reset_count(ctx.state), again),
                    "action": f"/x/{code}/reset",
                    "yes": words.RESET,
                    "fields": {"confirmed": "1", "mark": mark},
                    "back": f"/x/{code}",
                }
            return f"/x/{code}"

        return await transact(request, code, work)
