"""What the phone's ``/api/v1`` answers look like: the pages' views shaped as JSON, with every
word from ``words``. Routes and writes are in ``phone``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from fieldkit import api  # type: ignore[import-untyped,import-not-found]
from fieldkit.db import fingerprint  # type: ignore[import-untyped,import-not-found]

from . import play, play_web, review_web, rules, store, views, words
from .jsx import parse_date_ms
from .md import md
from .sanitize import sanitize

MAX_COUNT, MAX_MINUTES = 10000, 10080  # what the exam page's form accepts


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


def _kept(b: dict[str, Any], st: dict[str, Any], now: datetime) -> dict[str, str]:
    """What the phone compares with the copies it has. The bank's own content counts, since its
    ``importedAt`` is the file's word; so do the cards due, which change by the clock alone.
    """
    own = [
        [(r["questionId"], r["at"]) for r in st[k]]
        for k in ("overrides", "reviews", "notes")
    ]
    said = [words.OFFLINE, words.REVEAL, words.UNDESCRIBED_IMAGE]
    questions = fingerprint(
        store.dumps([b["exam"], b["questions"], own, said]), short=True
    )
    marks = [questions, store.progress_mark(st), sorted(rules.due_ids(st, now))]
    return {
        "questions": questions,
        "picks": fingerprint(store.dumps(marks), short=True),
    }


def _study(ctx: play.Ctx, s: play.Session) -> dict[str, Any] | None:
    """Where a study session stands, for the phone to carry on without a connection. ``picks`` is as
    ``offline.Late`` has it. ``None`` when a question shown has since changed in the bank: the
    phone has only the new one."""

    def picks(q: dict[str, Any]) -> list[int]:
        given = s["given"].get(q["id"], "")
        if not given:
            return []
        if not rules.is_interactive(q):
            return [i for i, c in enumerate(q["choices"]) if c["letter"] in given]
        items = q["enrichment"]["interactive"]["items"]
        return [
            it["options"].index(part) if part in it["options"] else -1
            for it, part in zip(items, given.split(rules.SEP))
        ]

    qs = play.questions(ctx, s)
    for i in s.get("reveals", {}):
        old, new = s["reveals"][i]["question"], ctx.by_id.get(i)
        if new is None or play.layout_rev(old) != play.layout_rev(new):
            return None
    return {
        "mode": s["mode"],
        "ids": [q["id"] for q in qs],
        "answers": [
            {
                "id": q["id"],
                "picks": picks(q),
                "checked": bool(s["checked"].get(q["id"])),
            }
            for q in qs
            if s["given"].get(q["id"]) or s["checked"].get(q["id"])
        ],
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
        "offline": _kept(b, st, now),
        "offline_study": words.OFFLINE_STUDY,
    }


def _reveal(
    code: str,
    q: dict[str, Any],
    v: dict[str, Any],
    st: dict[str, Any],
    *,
    historical: bool = False,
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
        "community_summary": v["communitySummary"] or None,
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
        "can_override": not historical and not rules.is_interactive(q),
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
        "navigator_label": words.NAVIGATOR if exam else None,
        "navigator_close": words.CLOSE if exam else None,
        "study": None if exam else _study(ctx, s),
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
                "html": sanitize(c["html"], code, choice=True),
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
        question["reveal"] = _reveal(code, q, v, ctx.state, historical=p["historical"])
        if not p["historical"] and not inter:
            question["question_revision"] = store.question_rev(q)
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
        "show_answer": (
            words.show_label(p["ready"]) if not exam and not p["checked"] else None
        ),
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
                    **({} if play.can_open(ctx, x) else {"can_open": False}),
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
        "question_revision": store.question_rev(q),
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
                    "html": sanitize(c["html"], code, choice=True),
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


def _review_item(code: str, q: dict[str, Any], rev: str) -> dict[str, Any]:
    inter = q["enrichment"]["interactive"]
    picked = review_web.item_choices(q)
    e = q.get("enrichment") or {}
    image = q["suggestedImage"]
    return {
        "id": q["id"],
        "number": q["number"],
        "short_label": words.qnum(q["number"]),
        "kind": q["kind"],
        "seen": rev,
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
