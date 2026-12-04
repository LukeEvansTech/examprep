"""JSON for the phone app under ``/api/v1``, read and written through the pages' own functions.

No sign-in here: the gateway checks the phone's token on the same route as the browser's cookie.
Keys are snake_case, times ISO 8601 in UTC or null, lists are ``api.paged``, errors are
``{"error": ...}``. Every word shown comes from ``words`` (or ``play.MODE_NAME``,
``views.BASIS``), as on the pages.

What a write carries as ``seen``:

- a move in the open session (pick, show, mark, go, finish, done): the session's
  ``play.version``, which the player's forms carry too; the session's id is in the path;
- a start: the id of the unfinished session the phone showed and agrees to abandon, or null;
- a note: the note text shown; an override: the override shown (null for none);
- a review: the transcription's fingerprint (``store.transcription_rev``), as its form;
- a reset: the progress mark (``store.progress_mark``), as its confirmation.

Each check runs inside the write's ``BEGIN IMMEDIATE`` transaction. Stale is 409 with
``current``; a write the state does not allow is 422; an unknown exam, question or session
is 404. An exam past its deadline is finished as of the deadline by whichever request comes
first, as on the pages: a move after it answers 422 and the session reads as finished.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fieldkit import api, guard  # type: ignore[import-untyped,import-not-found]
from pydantic import BaseModel, ConfigDict, Field

from . import play, play_web, review_web, rules, store, views, words
from .jsx import parse_date_ms
from .md import md
from .sanitize import sanitize

USER_ID = play_web.USER_ID
MAX_COUNT, MAX_MINUTES = 10000, 10080  # what the exam page's form accepts
MAX_NOTE = 20000
OVER = "This session has finished."
STEP_REFUSED = "That cannot be done to this question now."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Start(_Body):
    start: str
    seen: str | None = None
    count: int | None = None
    minutes: int | None = None
    topic: str = ""


class Seen(_Body):
    seen: str


class Pick(Seen):
    qid: str
    letter: str | None = None
    item: list[int] | None = Field(default=None, min_length=2, max_length=2)


class OnQuestion(Seen):
    qid: str


class Go(Seen):
    to: int


class Flag(_Body):
    flagged: bool


class Note(_Body):
    seen: str
    text: str


class Override(_Body):
    seen: str | None
    answer: str


class Review(_Body):
    seen: str
    action: str
    items: list[int] | None = None


def _at(stamp: str | None) -> str | None:
    """A stored time (``toISOString``) as the phone reads it; unreadable is null."""
    ms = parse_date_ms(stamp or "")
    return None if ms is None else api.iso(datetime.fromtimestamp(ms / 1000, UTC))


def _page(rows: list, request: Request) -> dict[str, Any]:
    page = api.page_number(request)
    start = (page - 1) * api.PER_PAGE
    return api.paged(rows[start : start + api.PER_PAGE], page, len(rows), api.PER_PAGE)


def _open(st: dict[str, Any]) -> dict[str, Any] | None:
    """The unfinished session as stored, or ``None``."""
    s: Any = (st["session"] or {}).get("data")
    return s if play.is_session(s) and not s.get("finished") else None


def _resume(st: dict[str, Any]) -> dict[str, Any] | None:
    s = _open(st)
    if s is None:
        return None
    mode = play.MODE_NAME[s["mode"]]
    return {
        "sid": s["id"],
        "mode": mode,
        "answered": len(s["given"]),
        "total": len(s["ids"]),
        "text": words.resume(mode, len(s["given"]), len(s["ids"])),
    }


def _listed(e: dict[str, Any], b: dict[str, Any], st: dict[str, Any], now) -> dict:
    to_review = rules.stats(b["questions"], st, now)["toReview"]
    return {
        "code": e["code"],
        "code_label": e["code"].upper(),
        "title": e["title"],
        "question_count": e["count"],
        "total_on_site": e["totalOnSite"],
        "imported": words.imported(e["count"], e["totalOnSite"]),
        "imported_at": _at(e["importedAt"]),
        "in_progress": _resume(st),
        "to_review": to_review,
        "to_review_text": words.to_review(to_review),
    }


def _exam(b: dict[str, Any], st: dict[str, Any], tz: str, now: datetime) -> dict:
    """Everything the exam page shows and offers."""
    v = views.exam_page(b, st, tz, now)
    s, head = v["stats"], v["head"]
    to_review = s["toReview"]

    def card(m: dict[str, Any]) -> dict[str, Any]:
        off = m["key"] == "weak" and not s["weak"]
        return {
            "key": m["key"],
            "title": m["title"],
            "text": m["text"].format(due=s["due"], weak=s["weak"]),
            "buttons": [{**x, "enabled": not off} for x in m["buttons"]],
        }

    return {
        "code": b["exam"]["code"],
        "code_label": head["code"],
        "title": head["title"],
        "question_count": head["count"],
        "total_on_site": head["totalOnSite"],
        "imported": words.imported(head["count"], head["totalOnSite"]),
        "imported_at": _at(b["importedAt"]),
        "headings": words.HEADINGS,
        "browse_label": words.BROWSE_ALL,
        "topics_empty": None if v["topics"] else words.NO_BANK,
        "history_empty": None if v["history"] else words.NO_HISTORY,
        "tiles": [
            {
                "key": "seen",
                "label": words.TILES["seen"],
                "value": f"{s['seen']}/{s['total']}",
            },
            {
                "key": "accuracy",
                "label": words.TILES["accuracy"],
                "value": f"{s['pct']}%",
            },
            {"key": "due", "label": words.TILES["due"], "value": str(s["due"])},
            {"key": "weak", "label": words.TILES["weak"], "value": str(s["weak"])},
        ],
        "in_progress": _resume(st),
        "to_review": to_review,
        "to_review_text": words.to_review(to_review),
        "start": {
            "modes": [card(m) for m in words.MODES],
            "count": {
                "label": words.COUNT_LABEL,
                "default": play.default_count(b, s),
                "min": 1,
                "max": min(s["total"], MAX_COUNT),
            },
            "minutes": {
                "label": words.MINUTES_LABEL,
                "default": b["exam"]["settings"]["minutes"],
                "min": 1,
                "max": MAX_MINUTES,
            },
            "topic": {
                "label": words.TOPIC_LABEL,
                "choices": [{"value": "", "label": words.ALL_TOPICS}]
                + [{"value": t["topic"], "label": t["topic"]} for t in v["topics"]],
            },
            "abandon": {"text": words.ABANDON, "yes": words.ABANDON_YES},
        },
        "topics": [
            {
                "topic": t["topic"],
                "name": t["name"],
                "seen": t["seen"],
                "total": t["total"],
                "seen_text": f"{t['seen']}/{t['total']}",
                "pct": t["pct"],
                "right_text": words.NOT_SEEN if t["pct"] is None else f"{t['pct']}%",
                "result": (
                    None if t["pct"] is None else words.topic_word(t["cls"] == "ok")
                ),
                "passed": None if t["pct"] is None else t["cls"] == "ok",
                "tone": "plain" if t["pct"] is None else words.tone(t["cls"] == "ok"),
                "seen_label": words.TOPIC_SEEN,
            }
            for t in v["topics"]
        ],
        "history": [
            {
                "date": r["date"],
                "correct": r["correct"],
                "total": r["total"],
                "pct": r["pct"],
                "score_text": f"{r['correct']}/{r['total']} "
                + (words.NOT_SEEN if r["pct"] is None else f"{r['pct']}%"),
                "passed": r["cls"] == "ok",
                "result": words.pass_word(r["cls"] == "ok"),
                "tone": words.tone(r["cls"] == "ok"),
                "time_text": f"{r['mins']}m",
            }
            for r in v["history"]
        ],
        "reset": {
            "label": words.RESET,
            "note": words.RESET_NOTE,
            "seen": store.progress_mark(st),
            "prompt": words.reset_prompt(review_web.reset_count(st)),
        },
    }


def _reveal(
    code: str, q: dict[str, Any], v: dict[str, Any], st: dict[str, Any]
) -> dict[str, Any]:
    """The panel the pages show once an answer is out: where it comes from, why, notes."""
    e = q.get("enrichment") or {}
    image = v["suggestedImage"]
    return {
        "labels": words.REVEAL,
        "suggested": v["suggested"] or None,
        "suggested_image_url": (
            f"/img/{code}/{image}" if image and not v["suggested"] else None
        ),
        "docs_answer": v["docsAnswer"] or None,
        "community_label": words.community(v["etTotal"]),
        "community": [{"answer": a, "percent": p} for a, p in v["community"]],
        "ours_label": words.ours(v["oursTotal"]),
        "ours": [{"answer": a, "percent": p} for a, p in v["ours"]],
        "override": v["override"],
        "explanation_html": md(e["explanation"]) if e.get("explanation") else None,
        "explanation_note": (
            words.why_note(e.get("review")) if e.get("explanation") else None
        ),
        "sources": [
            {
                "title": src["title"],
                "url": (
                    src["url"]
                    if src["url"].startswith(("http://", "https://"))
                    else None
                ),
            }
            for src in v["sources"]
        ],
        "note": v["note"],
        "can_override": not rules.is_interactive(q),
        "flag": {"flagged": v["flagged"], "label": words.flag_label(v["flagged"])},
        "buttons": {
            "save_note": words.SAVE_NOTE,
            "save_answer": words.SAVE_ANSWER,
            "clear_answer": words.CLEAR_ANSWER,
        },
        "needs_review": words.NOT_REVIEWED if rules.needs_review(q, st) else None,
    }


def _answer_line(v: dict[str, Any], inter: bool, see: str) -> dict[str, Any]:
    return {
        "answer": see if inter else (v["want"] or words.NOT_SEEN),
        "basis": v["badge"],
        "disputed": words.DISPUTED if v["disputed"] else None,
    }


def _marked(revealed: bool, chosen: bool, right: bool) -> dict[str, Any]:
    """Right or Wrong on a revealed choice, as the page colours it: the right ones, and a
    chosen one that is not right; nothing before the reveal."""
    if revealed and (right or chosen):
        return {"result": words.right_word(right), "tone": words.tone(right)}
    return {"result": None, "tone": None}


def _playing(ctx: play.Ctx, s: play.Session) -> dict[str, Any]:
    """The player page as data. Nothing about the right answer is sent until the page shows it:
    in a study mode once revealed, in an exam never."""
    view = play_web.player_view(ctx, s)
    p = view["p"]
    exam, code = p["is_exam"], ctx.code
    out: dict[str, Any] = {
        "state": "playing",
        "sid": p["sid"],
        "seen": p["seen"],
        "mode": p["mode"],
        "is_exam": exam,
        "index": p["index"],
        "total": p["total"],
        "position": words.position(p["index"], p["total"]),
        "answered": p["answered"],
        "deadline_at": _at(s.get("deadline")) if exam else None,
        "seconds_left": None if p["left_ms"] is None else p["left_ms"] // 1000,
        "time_left": None if p["left"] is None else words.time_left(p["left"]),
        "navigator": (
            [
                {
                    "index": g["to"],
                    "number": g["n"],
                    "here": g["here"],
                    "answered": g["done"],
                    "marked": g["marked"],
                    "label": words.square(g["n"], g["done"], g["marked"]),
                }
                for g in p["grid"]
            ]
            if exam
            else []
        ),
        "navigator_close": words.CLOSE if exam else None,
        "question": None,
        "empty": words.NO_MATCH if p["q"] is None else None,
    }
    q = p["q"]
    left = sum(1 for i in s["ids"] if not s["given"].get(i))
    if q is None:
        out["actions"] = {"done": words.DONE}
        return out
    v, revealed, inter = view["v"], p["revealed"], p["interactive"]
    question: dict[str, Any] = {
        "id": q["id"],
        "number": q["number"],
        "short_label": words.qnum(q["number"]),
        "topic": views.short_topic(q["topic"]),
        "stem_html": sanitize(q["stemHtml"], code),
        "choose": words.choose(q["pick"]) if not inter else None,
        "pick": q["pick"],
        "given": p["given"] or None,
        "checked": p["checked"],
        "revealed": revealed,
        "marked": p["marked_here"],
        "choices": [],
        "interactive": None,
        "outcome": None,
        "reveal": None,
    }
    if inter:
        question["interactive"] = {
            "context": inter.get("context") or None,
            "items": [
                {
                    "label": item["label"],
                    "options": [
                        {
                            "index": j,
                            "text": o,
                            "chosen": p["parts"][i] == o,
                            "right": (o == p["want"][i]) if revealed else None,
                            **_marked(revealed, p["parts"][i] == o, o == p["want"][i]),
                        }
                        for j, o in enumerate(item["options"])
                    ],
                    "right": (p["parts"][i] == p["want"][i]) if revealed else None,
                    **_marked(revealed, True, p["parts"][i] == p["want"][i]),
                }
                for i, item in enumerate(inter["items"])
            ],
        }
    else:
        question["choices"] = [
            {
                "letter": c["letter"],
                "html": sanitize(c["html"], code),
                "chosen": c["letter"] in p["given"],
                "right": (c["letter"] in p["want"]) if revealed else None,
                **_marked(
                    revealed, c["letter"] in p["given"], c["letter"] in p["want"]
                ),
            }
            for c in q["choices"]
        ]
    if revealed:
        question["outcome"] = {
            "ok": p["ok"],
            "text": words.outcome(p["ok"]),
            "tone": words.tone(bool(p["ok"])),
            **_answer_line(v, bool(inter), words.SEE_ITEMS),
        }
        question["reveal"] = _reveal(code, q, v, ctx.state)
    out["question"] = question
    last = p["last"]
    out["actions"] = {
        "previous": (
            {"label": words.PREVIOUS, "to": p["index"] - 1} if p["index"] else None
        ),
        "next": (
            {"label": words.NEXT, "to": p["index"] + 1}
            if p["can_next"] and not last
            else None
        ),
        "finish": {"label": words.FINISH} if p["can_next"] and last else None,
        "mark": words.mark_label(p["marked_here"]) if exam else None,
        "show_answer": words.SHOW_ANSWER if not exam and not p["checked"] else None,
        "flag": (
            None
            if revealed
            else {"flagged": v["flagged"], "label": words.flag_label(v["flagged"])}
        ),
        "end_exam": words.end_exam(p["answered"], p["total"]) if exam else None,
        "finish_prompt": words.finish_prompt(left) if exam else None,
        "finish_yes": words.FINISH_YES if exam and left else None,
    }
    return out


def _finished(ctx: play.Ctx, s: play.Session) -> dict[str, Any]:
    r = play.results(ctx, s)
    return {
        "state": "finished",
        "sid": s["id"],
        "seen": play.version(s),
        "results": {
            "heading": words.finished(r["mode"]),
            "mode": r["mode"],
            "is_exam": r["is_exam"],
            "right": r["right"],
            "total": r["total"],
            "pct": r["pct"],
            "score": words.score(r["right"], r["total"], r["pct"]),
            "passed": r["pass"] if r["is_exam"] else None,
            "result": words.pass_word(r["pass"]) if r["is_exam"] else None,
            "pass_pct": r["pass_pct"] if r["is_exam"] else None,
            "pass_text": (
                words.pass_at(r["pass"], r["pass_pct"]) if r["is_exam"] else None
            ),
            "tone": words.tone(not r["is_exam"] or r["pass"]),
            "rows": [
                {
                    "id": x["id"],
                    "number": x["number"],
                    "short_label": words.qnum(x["number"]),
                    "ok": x["ok"],
                    "result": words.right_word(x["ok"]),
                    "tone": words.tone(x["ok"]),
                    "given": x["given"] or None,
                    "given_text": x["given"] or words.UNANSWERED,
                    "disputed": words.DISPUTED if x["disputed"] else None,
                }
                for x in r["rows"]
            ],
        },
        "actions": {"done": words.DONE},
    }


def session_view(ctx: play.Ctx, s: play.Session) -> dict[str, Any]:
    """The open session as the player page shows it: playing, or its results."""
    return _finished(ctx, s) if s.get("finished") else _playing(ctx, s)


def _current(ctx: play.Ctx) -> dict[str, Any] | None:
    s = play.saved(ctx)
    return None if s is None else {"sid": s["id"], "version": play.version(s)}


def _near(q: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": q["id"],
        "number": q["number"],
        "short_label": words.qnum(q["number"]),
    }


def _question(code: str, b: dict[str, Any], st: dict[str, Any], qid: str) -> dict:
    """A question's own page: the answer is always shown there, as on the page."""
    qs = b["questions"]
    at = next((i for i, x in enumerate(qs) if x["id"] == qid), None)
    if at is None:
        raise api.Problem(404, "No question has that id in this exam.")
    q = qs[at]
    v = views.question(q, st)
    inter = q["enrichment"]["interactive"] if rules.is_interactive(q) else None
    want = (v["want"] or "").split(rules.SEP) if inter else []
    return {
        "id": q["id"],
        "number": q["number"],
        "short_label": words.qnum(q["number"]),
        "topic": views.short_topic(q["topic"]),
        "stem_html": sanitize(q["stemHtml"], code),
        "choose": None if inter else words.choose(q["pick"]),
        "answer_badge": words.ANSWER_BADGE,
        "choices": (
            []
            if inter
            else [
                {
                    "letter": c["letter"],
                    "html": sanitize(c["html"], code),
                    "right": bool(v["want"]) and c["letter"] in v["want"],
                }
                for c in q["choices"]
            ]
        ),
        "interactive": (
            {
                "context": inter.get("context") or None,
                "items": [
                    {
                        "label": item["label"],
                        "options": [
                            {
                                "index": j,
                                "text": o,
                                "right": i < len(want) and o == want[i],
                            }
                            for j, o in enumerate(item["options"])
                        ],
                    }
                    for i, item in enumerate(inter["items"])
                ],
            }
            if inter
            else None
        ),
        **_answer_line(v, bool(inter), words.SEE_ITEMS_BELOW),
        "flagged": words.FLAGGED if v["flagged"] else None,
        "reveal": _reveal(code, q, v, st),
        "before": _near(qs[at - 1]) if at else None,
        "after": _near(qs[at + 1]) if at + 1 < len(qs) else None,
    }


def _differ(item: dict[str, Any]) -> bool:
    return bool(item.get("docsAnswer")) and item.get("docsAnswer") != item.get("answer")


def _review_item(code: str, q: dict[str, Any]) -> dict[str, Any]:
    inter = q["enrichment"]["interactive"]
    picked = review_web.item_choices(q)
    e = q.get("enrichment") or {}
    image = q["suggestedImage"]
    return {
        "id": q["id"],
        "number": q["number"],
        "short_label": words.qnum(q["number"]),
        "kind": q["kind"],
        "seen": store.transcription_rev(inter),
        "instruction": words.REVIEW_HOW,
        "stem_html": sanitize(q["stemHtml"], code),
        "suggested_image_url": f"/img/{code}/{image}" if image else None,
        "suggested_image_label": words.ANSWER_IMAGE if image else None,
        "context": inter.get("context") or None,
        "items": [
            {
                "label": item["label"],
                "docs_differ": _differ(item),
                "docs_differ_text": words.DOCS_DIFFER if _differ(item) else None,
                "options": [
                    {
                        "index": j,
                        "text": o,
                        "picked": o == picked[i],
                        "examtopics": o == item.get("answer"),
                        "docs": o == item.get("docsAnswer"),
                        "badges": [
                            words.REVIEW_BADGES[k]
                            for k, on in (
                                ("examtopics", o == item.get("answer")),
                                ("docs", o == item.get("docsAnswer")),
                            )
                            if on
                        ],
                    }
                    for j, o in enumerate(item["options"])
                ],
            }
            for i, item in enumerate(inter["items"])
        ],
        "explanation_html": md(e["explanation"]) if e.get("explanation") else None,
        "actions": {"accept": words.CONFIRM_REVIEW, "reject": words.REJECT_REVIEW},
    }


def install(  # pylint: disable=too-many-locals,too-many-statements
    app: FastAPI, env: play_web.Env, version: str, tz: str
) -> None:
    """Add the phone's routes, behind the pages' cross-site rule (a phone sends no Origin)."""
    router = APIRouter(prefix=api.PREFIX, dependencies=[Depends(guard.same_origin)])
    db = env.db

    def read(code: str) -> tuple[dict[str, Any], dict[str, Any]]:
        b = store.bank(db, code) if play_web.EXAM_CODE.fullmatch(code) else None
        if b is None:
            raise api.Problem(404, "No exam has that code.")
        return b, store.state(db, USER_ID, code)

    def tx(code: str, work: Callable[[play.Ctx], Any]) -> Any:
        """Run ``work`` in the pages' write transaction. ``work`` returns its answer, or a
        ``Problem`` to raise once the transaction has committed (so an expiry it wrote stays).
        """
        out = play_web.run_tx(env, code, work)
        if isinstance(out, api.Problem):
            raise out
        return out

    # shortcut: no scheduler and no run ledger, so status is written here and the runs list
    # is always one empty page; if the app gains a ledger, use api.mount instead.
    @router.get("/status")
    def status() -> dict[str, Any]:
        return {
            "name": "examprep",
            "version": version,
            "api": api.VERSION,
            "running": False,
            "last_run": None,
            "last_success_at": None,
            "next_run_at": None,
        }

    @router.get("/runs")
    def runs(request: Request) -> dict[str, Any]:
        return api.paged([], api.page_number(request), 0)

    @router.get("/exams")
    def exams(request: Request) -> dict[str, Any]:
        now = env.clock()
        rows = []
        for e in store.exams(db):
            b, st = read(e["code"])
            rows.append(_listed(e, b, st, now))
        return {
            **_page(rows, request),
            "title": words.TITLES["exams"],
            "titles": words.TITLES,
            "count_text": words.counted(len(rows), "exam", "exams"),
            "empty": (
                None if rows else {"title": words.NO_EXAMS, "text": words.NO_EXAMS_LINE}
            ),
        }

    @router.get("/exams/{code}")
    def exam(code: str) -> dict[str, Any]:
        b, st = read(code)
        return _exam(b, st, tz, env.clock())

    @router.get("/exams/{code}/questions")
    def browse(request: Request, code: str) -> dict[str, Any]:
        b, st = read(code)
        filt = request.query_params.get("filter", "all")
        if filt not in views.FILTERS:
            raise api.Problem(400, f"filter must be one of {', '.join(views.FILTERS)}")
        rows = views.browse(b, st, filt, request.query_params.get("q", ""))
        out = _page(
            [
                {
                    "id": r["id"],
                    "number": r["number"],
                    "text": r["text"],
                    "last_try": r["dot"] or None,
                    "last_try_text": words.LAST_TRY[r["dot"]],
                    "last_try_tone": words.LAST_TRY_TONES[r["dot"]],
                    "short_label": words.qnum(r["number"]),
                    "marks": [label for k, label in words.MARKS.items() if r[k]],
                    "mark_badges": [
                        {"key": k, "label": label, "tone": words.MARK_TONES[k]}
                        for k, label in words.MARKS.items()
                        if r[k]
                    ],
                }
                for r in rows
            ],
            request,
        )
        return {
            **out,
            "shown": words.shown(len(rows), len(b["questions"])),
            "filters": views.FILTERS,
            "title": words.TITLES["questions"],
            "search_prompt": words.SEARCH_PROMPT,
            "filter_label": words.FILTER_LABEL,
            "filter_choices": [
                {"key": k, "label": words.FILTER_LABELS[k]} for k in views.FILTERS
            ],
            "count_text": words.counted(len(rows), "question", "questions"),
            "empty": (
                words.NO_BANK
                if not b["questions"]
                else None if rows else words.NO_QUESTION_MATCH
            ),
        }

    @router.get("/exams/{code}/questions/{qid}")
    def question(code: str, qid: str) -> dict[str, Any]:
        b, st = read(code)
        return _question(code, b, st, qid)

    def on_question(code: str, qid: str, change: Callable[[play.Ctx], Any]) -> dict:
        def work(ctx: play.Ctx) -> Any:
            if qid not in ctx.by_id:
                return api.Problem(404, "No question has that id in this exam.")
            return change(ctx)

        tx(code, work)
        b, st = read(code)
        return _question(code, b, st, qid)

    @router.put("/exams/{code}/questions/{qid}/flag")
    def flag(code: str, qid: str, body: Flag) -> dict[str, Any]:
        """The page's flag form: the state wanted, so a repeat changes nothing."""
        return on_question(
            code,
            qid,
            lambda ctx: play.toggle_flag(ctx, qid, "on" if body.flagged else "off"),
        )

    @router.put("/exams/{code}/questions/{qid}/note")
    def note(code: str, qid: str, body: Note) -> dict[str, Any]:
        if len(body.text) > MAX_NOTE:
            raise api.Problem(422, f"A note is at most {MAX_NOTE} characters.")

        def change(ctx: play.Ctx) -> Any:
            now = next(
                (n["text"] for n in ctx.state["notes"] if n["questionId"] == qid), ""
            )
            if body.seen != now:
                return api.Problem(
                    409, "This has changed since it was loaded. Reload it.", current=now
                )
            return play.save_note(ctx, qid, body.text)

        return on_question(code, qid, change)

    @router.put("/exams/{code}/questions/{qid}/override")
    def override(code: str, qid: str, body: Override) -> dict[str, Any]:
        def change(ctx: play.Ctx) -> Any:
            if rules.is_interactive(ctx.by_id[qid]):
                return api.Problem(
                    422, "A hotspot or drag-drop answer has no override."
                )
            now = views.question(ctx.by_id[qid], ctx.state)["override"]
            if body.seen != now:
                return api.Problem(
                    409, "This has changed since it was loaded. Reload it.", current=now
                )
            if body.answer.strip() and play.letters(body.answer) is None:
                return api.Problem(422, "An answer is one or more letters.")
            return play.save_override(ctx, qid, body.answer)

        return on_question(code, qid, change)

    @router.post("/exams/{code}/sessions")
    def start(code: str, body: Start) -> dict[str, Any]:
        """The exam page's start form. ``seen`` names the unfinished session to abandon."""
        if body.start not in play_web.STARTS:
            raise api.Problem(422, f"start must be one of {', '.join(play_web.STARTS)}")
        if body.count is not None and not 1 <= body.count <= MAX_COUNT:
            raise api.Problem(422, f"count must be from 1 to {MAX_COUNT}")
        if body.minutes is not None and not 1 <= body.minutes <= MAX_MINUTES:
            raise api.Problem(422, f"minutes must be from 1 to {MAX_MINUTES}")

        def work(ctx: play.Ctx) -> Any:
            if body.topic and body.topic not in {
                q["topic"] for q in ctx.bank["questions"]
            }:
                return api.Problem(422, "No topic has that name in this exam.")
            got, s = play_web.begin(
                ctx,
                env,
                body.start,
                count=body.count,
                minutes=body.minutes,
                topic=body.topic,
                expect=body.seen,
            )
            if got == "none" or s is None:
                return api.Problem(422, words.NO_MATCH)
            if got == "ask":
                current = {"sid": s["id"], "version": play.version(s)}
                return api.Problem(409, words.ABANDON, current=current)
            ctx.reload()
            return session_view(ctx, s)

        return tx(code, work)

    @router.get("/exams/{code}/session")
    def session(code: str) -> dict[str, Any]:
        """The open session, as the player page shows it; an exam past its deadline is finished
        here, as the page does."""

        def work(ctx: play.Ctx) -> Any:
            s = play.saved(ctx)
            if s is None:
                return api.Problem(404, words.NO_SESSION)
            s = play.expire(ctx, s) or s
            ctx.reload()
            return session_view(ctx, s)

        return tx(code, work)

    def moved(
        code: str,
        sid: str,
        seen: str,
        step: Callable[[play.Ctx, play.Session], play.Session | None],
        check: Callable[[play.Ctx, play.Session], str | None] | None = None,
    ) -> dict[str, Any]:
        """One move through the player's own ``move``; ``check`` refuses a move the step
        would ignore, with a sentence."""
        said: list[str] = []

        def guarded(ctx: play.Ctx, s: play.Session) -> play.Session | None:
            why = check(ctx, s) if check else None
            if why:
                said.append(why)
                return None
            return step(ctx, s)

        def work(ctx: play.Ctx) -> Any:
            got = play_web.move(ctx, sid, seen, guarded)
            if got == "none":
                return api.Problem(404, words.NO_SESSION)
            if got in ("other", "stale"):
                return api.Problem(
                    409,
                    "This has changed since it was loaded. Reload it.",
                    current=_current(ctx),
                )
            if got == "over":
                return api.Problem(422, OVER)
            if got == "refused":
                return api.Problem(422, said[0] if said else STEP_REFUSED)
            ctx.reload()
            return session_view(ctx, play.saved(ctx))  # type: ignore[arg-type]

        return tx(code, work)

    def here(qid: str) -> Callable[[play.Ctx, play.Session], str | None]:
        def check(ctx: play.Ctx, s: play.Session) -> str | None:
            q = play.here(ctx, s)
            return (
                None
                if q is not None and q["id"] == qid
                else "That is not the question the session is on."
            )

        return check

    @router.post("/exams/{code}/sessions/{sid}/pick")
    def pick(code: str, sid: str, body: Pick) -> dict[str, Any]:
        """A tap on a choice (``letter``) or on an item's option (``item``: item, option)."""
        if (body.letter is None) == (body.item is None):
            raise api.Problem(422, "Send a letter or an item, not both.")

        def check(ctx: play.Ctx, s: play.Session) -> str | None:
            why = here(body.qid)(ctx, s)
            if why:
                return why
            q = play.here(ctx, s)
            assert q is not None  # here() said it is the current question
            if s["mode"] != "exam" and s["checked"].get(body.qid):
                return "The answer is already shown."
            if rules.is_interactive(q):
                items = q["enrichment"]["interactive"]["items"]
                i = body.item
                if (
                    i is None
                    or not 0 <= i[0] < len(items)
                    or not 0 <= i[1] < len(items[i[0]]["options"])
                ):
                    return "That question has no such item and option."
            elif body.letter not in {c["letter"] for c in q["choices"]}:
                return "That question has no such choice."
            return None

        item = (body.item[0], body.item[1]) if body.item else None
        return moved(
            code,
            sid,
            body.seen,
            lambda ctx, s: play.pick(ctx, s, body.qid, body.letter or "", item),
            check,
        )

    @router.post("/exams/{code}/sessions/{sid}/show")
    def show(code: str, sid: str, body: OnQuestion) -> dict[str, Any]:
        def check(ctx: play.Ctx, s: play.Session) -> str | None:
            if s["mode"] == "exam":
                return "An exam shows no answers until it is finished."
            return here(body.qid)(ctx, s) or (
                "The answer is already shown." if s["checked"].get(body.qid) else None
            )

        return moved(
            code, sid, body.seen, lambda ctx, s: play.show(ctx, s, body.qid), check
        )

    @router.post("/exams/{code}/sessions/{sid}/mark")
    def mark(code: str, sid: str, body: OnQuestion) -> dict[str, Any]:
        def check(ctx: play.Ctx, s: play.Session) -> str | None:
            if s["mode"] != "exam":
                return "Only an exam marks questions for review."
            return here(body.qid)(ctx, s)

        return moved(
            code, sid, body.seen, lambda ctx, s: play.mark(ctx, s, body.qid), check
        )

    @router.post("/exams/{code}/sessions/{sid}/go")
    def go(code: str, sid: str, body: Go) -> dict[str, Any]:
        def check(ctx: play.Ctx, s: play.Session) -> str | None:
            n = len(play.questions(ctx, s))
            return None if 0 <= body.to < n else "No question has that position."

        return moved(
            code, sid, body.seen, lambda ctx, s: play.go(ctx, s, body.to), check
        )

    @router.post("/exams/{code}/sessions/{sid}/finish")
    def finish(code: str, sid: str, body: Seen) -> dict[str, Any]:
        """Finish now: the phone asks ``finish_prompt`` first, as the page does."""
        return moved(code, sid, body.seen, lambda ctx, s: play.finish(ctx, s, ctx.now))

    @router.post("/exams/{code}/sessions/{sid}/done")
    def done(code: str, sid: str, body: Seen) -> dict[str, Any]:
        """Leave the results (or a session whose questions are all gone): the page's Done."""

        def work(ctx: play.Ctx) -> Any:
            s = play.saved(ctx)
            if s is None:
                return api.Problem(404, words.NO_SESSION)
            if s["id"] != sid or body.seen != play.version(s):
                return api.Problem(
                    409,
                    "This has changed since it was loaded. Reload it.",
                    current=_current(ctx),
                )
            if not (s.get("finished") or not play.questions(ctx, s)):
                return api.Problem(422, "This session has not finished.")
            play.clear(ctx)
            ctx.reload()
            return None

        tx(code, work)
        b, st = read(code)
        return _exam(b, st, tz, env.clock())

    @router.get("/exams/{code}/review")
    def review_queue(request: Request, code: str) -> dict[str, Any]:
        b, st = read(code)
        rows = [r for r in views.browse(b, st, "all", "") if r["needsReview"]]
        out = _page(
            [
                {
                    "id": r["id"],
                    "number": r["number"],
                    "short_label": words.qnum(r["number"]),
                    "text": r["text"],
                }
                for r in rows
            ],
            request,
        )
        return {
            **out,
            "title": words.TITLES["review"],
            "lead": words.REVIEW_LEAD,
            "count_text": words.counted(len(rows), "question", "questions"),
            "empty": None if rows else words.NOTHING_TO_REVIEW,
        }

    def waiting(b: dict[str, Any], qid: str) -> dict[str, Any]:
        q = next((x for x in b["questions"] if x["id"] == qid), None)
        if q is None or not rules.is_interactive(q):
            raise api.Problem(404, "No transcribed question has that id in this exam.")
        return q

    @router.get("/exams/{code}/review/{qid}")
    def review_one(code: str, qid: str) -> dict[str, Any]:
        b, st = read(code)
        q = waiting(b, qid)
        if not rules.needs_review(q, st):
            raise api.Problem(422, "This question no longer waits for review.")
        return _review_item(code, q)

    @router.post("/exams/{code}/review/{qid}")
    def review(request: Request, code: str, qid: str, body: Review) -> dict[str, Any]:
        """The review form: ``accept`` with one option number per item, or ``reject``."""
        if body.action not in ("accept", "reject"):
            raise api.Problem(422, "action must be accept or reject")

        def work(ctx: play.Ctx) -> Any:
            q = waiting(ctx.bank, qid)
            if not rules.needs_review(q, ctx.state):
                return api.Problem(422, "This question no longer waits for review.")
            inter = q["enrichment"]["interactive"]
            rev = store.transcription_rev(inter)
            if body.seen != rev:
                return api.Problem(
                    409, "This has changed since it was loaded. Reload it.", current=rev
                )
            if body.action == "reject":
                review_web.record(ctx, q, None)
                return None
            got = body.items or []
            its = inter["items"]
            if len(got) != len(its) or any(
                not 0 <= n < len(it["options"]) for n, it in zip(got, its)
            ):
                return api.Problem(422, "Each item needs one of its own options.")
            review_web.record(ctx, q, [it["options"][n] for n, it in zip(got, its)])
            return None

        tx(code, work)
        return review_queue(request, code)

    @router.post("/exams/{code}/reset")
    def reset(code: str, body: Seen) -> dict[str, Any]:
        """The reset confirmation: ``seen`` is the progress mark the exam showed."""

        def work(ctx: play.Ctx) -> Any:
            if not review_web.reset_if(ctx, body.seen):
                return api.Problem(
                    409,
                    words.reset_prompt(review_web.reset_count(ctx.state), again=True),
                    current=store.progress_mark(ctx.state),
                )
            return None

        tx(code, work)
        b, st = read(code)
        return _exam(b, st, tz, env.clock())

    app.include_router(router)
