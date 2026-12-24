"""Studying without a connection, for the phone app: what it keeps, and the answers it sends later.

The phone keeps two answers. ``questions`` is every question a session can ask, as the player shows
it once revealed, with the player's words. ``picks`` is the list of questions each way to start would
give now, by the pages' own rule, so the phone holds no rule of its own. The exam's answer carries a
version of each, and the phone reads again only what changed.

A late answer is graded here, not where it was given. It is one ``answers`` row under the session's
id and the question's, as an online answer is, so sending it twice adds nothing.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI
from fieldkit import api, guard  # type: ignore[import-untyped,import-not-found]
from pydantic import BaseModel, ConfigDict, Field

from . import play, play_web, rules, words
from .phone_shapes import session_view

STARTS = {k: v for k, v in play_web.STARTS.items() if v[0] != "exam"}
SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class Late(BaseModel):
    """``picks`` is a choice's place in the question, or for items the option's place in each
    (-1 for none); ``layout`` is the question's as the phone kept it."""

    model_config = ConfigDict(extra="forbid")
    mode: str
    layout: str
    picks: list[int] = Field(max_length=200)
    age: Annotated[float, Field(ge=0, le=366 * 86400)]


def questions_kept(ctx: play.Ctx) -> dict[str, Any]:
    """Every playable question, revealed with nothing chosen, and the words of the player."""
    # no answers: a question here is not of any session, and each would search them all.
    # No flags: the player shows none once revealed, and each one set would send every question again.
    plain = replace(ctx, state={**ctx.state, "answers": [], "flags": []})
    out = []
    for q in ctx.bank["questions"]:
        if not rules.playable(q, ctx.state):
            continue
        s = {
            "id": "",
            "mode": "study",
            "ids": [q["id"]],
            "given": {},
            "checked": {q["id"]: True},
            "marked": [],
            "index": 0,
        }
        shown = session_view(plain, s)["question"]
        out.append({**shown, "layout": play.layout_rev(q)})
    return {"questions": out, "words": words.OFFLINE}


def picks(ctx: play.Ctx, env: play_web.Env) -> dict[str, Any]:
    """Per way to start and topic (empty for all of them), the questions a session would ask."""
    topics = ["", *sorted({q["topic"] for q in ctx.bank["questions"]})]
    out = []
    for start, (mode, order) in STARTS.items():
        name = play.MODE_NAME[mode]
        out.append(
            {
                "start": start,
                "mode": mode,
                "name": name,
                "heading": words.finished(name),
                "resume": words.resume(name, "{answered}", "{total}"),
                # the page shuffles these; the others are already in the order to ask
                "shuffle": mode != "srs" and not order,
                "topics": [
                    {
                        "topic": topic,
                        "ids": [
                            q["id"]
                            for q in rules.pick_questions(
                                ctx.bank["questions"],
                                ctx.state,
                                {"mode": mode, "topic": topic or None, "order": order},
                                ctx.now,
                                env.rng,
                            )
                        ],
                    }
                    for topic in topics
                ],
            }
        )
    return {"starts": out}


def _given(q: rules.Q, chosen: list[int]) -> str:
    """The places chosen as a session stores them."""
    if rules.is_interactive(q):
        items = q["enrichment"]["interactive"]["items"]
        if len(chosen) != len(items) or any(
            not -1 <= n < len(item["options"]) for n, item in zip(chosen, items)
        ):
            raise api.Problem(422, "That question has no such item and option.")
        parts = ["" if n < 0 else it["options"][n] for n, it in zip(chosen, items)]
        return play.SEP.join(parts) if any(parts) else ""
    letters = [c["letter"] for c in q["choices"]]
    if (
        len(chosen) > q["pick"]
        or len(set(chosen)) != len(chosen)
        or any(not 0 <= n < len(letters) for n in chosen)
    ):
        raise api.Problem(422, "That question has no such choice.")
    return "".join(sorted(letters[n] for n in chosen))


def record(ctx: play.Ctx, sid: str, qid: str, body: Late) -> dict[str, bool]:
    """Take one late answer. ``counted`` is false when it adds nothing: it came before, or from
    before the exam was started over, or its question no longer counts in practice."""
    if body.mode not in {mode for mode, _ in STARTS.values()}:
        raise api.Problem(422, "Only a study session is answered without a connection.")
    q = ctx.by_id.get(qid)
    if q is None:
        raise api.Problem(404, "No question has that id in this exam.")
    if body.layout != play.layout_rev(q):
        raise api.Problem(409, words.QUESTION_CHANGED)
    given = _given(q, body.picks)
    s = play.saved(ctx)
    is_open = s is not None and s["id"] == sid and not s.get("finished")
    if (is_open and s["mode"] == "exam") or ctx.c.execute(  # type: ignore[index]
        "SELECT 1 FROM results WHERE id = ?", (sid,)
    ).fetchone():
        raise api.Problem(422, "An exam is answered only in its own session.")
    at = ctx.now - timedelta(seconds=body.age)
    reset = ctx.c.execute(
        "SELECT at FROM resets WHERE user_id = ? AND exam = ?", (ctx.user_id, ctx.code)
    ).fetchone()
    if reset and play.stamp(at) <= reset["at"] or not rules.playable(q, ctx.state):
        return {"counted": False}
    late = {"id": sid, "exam": ctx.code, "mode": body.mode, "given": {qid: given}}
    counted = play.grade(ctx, late, [qid], at)
    if is_open and qid in s["ids"] and not s["checked"].get(qid):  # type: ignore[index]
        play.save(
            ctx,
            {
                **s,  # type: ignore[dict-item]
                "given": {**s["given"], qid: given},  # type: ignore[index]
                "checked": {**s["checked"], qid: True},  # type: ignore[index]
                # only onward: the session may have moved past this one on the web since
                "index": max(s["index"], s["ids"].index(qid)),  # type: ignore[index]
            },
        )
    return {"counted": counted}


def install(app: FastAPI, env: play_web.Env) -> None:
    """Add the routes, behind the pages' cross-site rule like the rest of the phone's."""
    router = APIRouter(
        prefix=f"{api.PREFIX}/exams/{{code}}", dependencies=[Depends(guard.same_origin)]
    )

    @router.get("/offline/questions")
    def kept(code: str) -> dict[str, Any]:
        return play_web.run_tx(env, code, questions_kept)

    @router.get("/offline/picks")
    def picked(code: str) -> dict[str, Any]:
        return play_web.run_tx(env, code, lambda ctx: picks(ctx, env))

    @router.put("/answers/{sid}/{qid}")
    def answer(code: str, sid: str, qid: str, body: Late) -> dict[str, bool]:
        if not SESSION_ID.fullmatch(sid):
            raise api.Problem(422, "That is not a session's id.")
        return play_web.run_tx(env, code, lambda ctx: record(ctx, sid, qid, body))

    app.include_router(router)
