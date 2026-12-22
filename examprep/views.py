"""What each read page shows, as plain data: the figures the Preact screens worked out in the
browser (``main.tsx`` ExamHome, ``Browse.tsx``, ``QuestionView.tsx`` Reveal), now worked out here.

Templates only lay these out. ``tests/test_pages.py`` checks them against the TypeScript.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import unescape
from typing import Any
from zoneinfo import ZoneInfo

from examprep import play, rules
from examprep.jsx import WS, js_round, js_trim, locale_key, parse_date_ms
from fieldkit import find  # type: ignore[import-untyped,import-not-found]

BASIS = {
    "community": "Community vote",
    "suggested+docs": "ExamTopics, confirmed by docs",
    "docs": "Docs (overrules ExamTopics)",
    "suggested": "ExamTopics only (unverified)",
}
FILTERS = ["all", "unseen", "wrong", "right", "flagged", "disputed", "notes"]
# en-GB short months as ICU spells them (September is "Sept")
MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sept",
    "Oct",
    "Nov",
    "Dec",
]
_TOPIC_PREFIX = re.compile(rf"^Topic [0-9]+,[{WS}]*")


def short_topic(topic: str) -> str:
    """``Topic 3, Storage`` shown as ``Storage``."""
    return _TOPIC_PREFIX.sub("", topic)


def short_date(at: str, tz: str) -> str:
    """``new Date(at).toLocaleDateString("en-GB", {day, month: "short"})`` in zone ``tz``."""
    ms = parse_date_ms(at)
    if ms is None:
        return "Invalid Date"
    d = datetime.fromtimestamp(ms / 1000, ZoneInfo(tz))
    return f"{d.day} {MONTHS[d.month - 1]}"


def _percent(correct: int, total: int) -> tuple[float | None, int | None]:
    """The exact percentage and its rounding; both ``None`` for an empty attempt."""
    if not total:
        return None, None  # shortcut: the TypeScript shows NaN%
    exact = correct / total * 100
    return exact, int(js_round(exact))


def exam_page(
    bank: dict[str, Any],
    state: dict[str, Any],
    tz: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The exam page: heading facts, stats, the topic table and the attempt history."""
    qs, pass_pct = bank["questions"], bank["exam"]["settings"]["passPct"]
    st = rules.stats(qs, state, now or datetime.now(UTC))
    st["pct"] = int(js_round(st["correct"] / st["seen"] * 100)) if st["seen"] else 0
    sess = (state["session"] or {}).get("data")
    topics = []
    for t in rules.topic_stats(qs, state):
        exact, pct = _percent(t["correct"], t["seen"]) if t["seen"] else (None, None)
        topics.append(
            {
                "topic": t["topic"],
                "name": short_topic(t["topic"]),
                "seen": t["seen"],
                "total": t["total"],
                "pct": pct,
                "cls": "" if exact is None else ("ok" if exact >= pass_pct else "bad"),
            }
        )
    history = []
    # b.at.localeCompare(a.at): newest first, ties keep their order
    for r in sorted(state["results"], key=lambda r: locale_key(r["at"]), reverse=True):
        exact, pct = _percent(r["correct"], r["total"])
        history.append(
            {
                "date": short_date(r["at"], tz),
                "at": r["at"],
                "pct": pct,
                "correct": r["correct"],
                "total": r["total"],
                "mins": r["seconds"] // 60,
                "seconds": r["seconds"],
                "cls": (
                    "bad"
                    if exact is None or exact < float(r.get("pass_mark", pass_pct))
                    else "ok"
                ),
            }
        )
    return {
        "head": {
            "code": bank["exam"]["code"].upper(),
            "title": bank["exam"]["title"],
            "count": len(qs),
            "totalOnSite": bank["exam"]["totalOnSite"],
            "imported": bank["importedAt"][:10],
        },
        "stats": st,
        "resume": (
            {
                "mode": play.MODE_NAME[sess["mode"]],
                "answered": len(sess["given"]),
                "total": len(sess["ids"]),
            }
            if sess is not None and play.is_session(sess) and not sess.get("finished")
            else None
        ),
        "topics": topics,
        "history": history,
    }


def _plain(html: str) -> str:
    html = re.sub(r"<[^>]+>", " ", html)
    html = re.sub(r"&[a-z]+;", " ", html)
    return js_trim(re.sub(f"[{WS}]+", " ", html))


def _strings(part: Any) -> list[str]:
    """Every string in a transcription, whatever its gaps: the importer checks no shape."""
    if isinstance(part, str):
        return [part]
    inner = part.values() if isinstance(part, dict) else part
    return (
        [s for p in inner for s in _strings(p)]
        if isinstance(part, (dict, list))
        else []
    )


def _words(x: dict[str, Any]) -> list[str]:
    """What a search reads of a question: its stem, and its choices or each part's options."""
    parts = [x["stemHtml"], *(c["html"] for c in x["choices"])]
    text = [unescape(re.sub(r"<[^>]+>", " ", part)) for part in parts]
    if rules.is_interactive(x):
        text += _strings(x["enrichment"]["interactive"])
    return text


def _utf16_head(s: str, n: int) -> str:
    """``s.slice(0, n)`` by UTF-16 code unit; a cut surrogate pair is dropped."""
    return s.encode("utf-16-le")[: 2 * n].decode("utf-16-le", "ignore")


def browse(
    bank: dict[str, Any], state: dict[str, Any], filt: str, query: str
) -> list[dict[str, Any]]:
    """The question list for a filter and a search (words of the question, its choices or the note
    on it, or ``#number``)."""
    last = rules.last_answers(state)
    noted = {n["questionId"]: n["text"] for n in state["notes"] if js_trim(n["text"])}
    q = js_trim(query)
    number = int(q.lstrip("#")) if re.fullmatch(r"#?[0-9]{1,99}", q) else None
    rows = []
    for x in bank["questions"]:
        a = last.get(x["id"])
        ok = {
            "all": True,
            "unseen": a is None,
            "wrong": a is not None and not a["correct"],
            "right": a is not None and a["correct"],
            "flagged": rules.is_flagged(state, x["id"]),
            "disputed": x["resolved"]["disputed"],
            "notes": x["id"] in noted,
        }.get(filt, True)
        if ok and (
            (number is not None and x["number"] == number)
            or find.matches(query, *_words(x), noted.get(x["id"]))
        ):
            rows.append(
                {
                    "id": x["id"],
                    "number": x["number"],
                    "dot": "" if a is None else ("ok" if a["correct"] else "bad"),
                    "flagged": rules.is_flagged(state, x["id"]),
                    "noted": x["id"] in noted,
                    "disputed": x["resolved"]["disputed"],
                    "needsReview": rules.needs_review(x, state),
                    "text": _utf16_head(_plain(x["stemHtml"]), 120),
                }
            )
    return rows


def question(q: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """A question's answer panel: the answer in force, where it comes from, and the votes."""
    e = q.get("enrichment")
    override = next(
        (o["answer"] for o in state["overrides"] if o["questionId"] == q["id"]), None
    )
    ours = state["ourVotes"].get(q["id"], {})
    ours_total = sum(ours.values())
    et_total = sum(v["votes"] for v in q["votes"])
    return {
        "want": rules.effective_answer(q, state),
        "badge": "Your override" if override else BASIS[q["resolved"]["basis"]],
        "disputed": q["resolved"]["disputed"],
        "suggested": q["suggested"],
        "suggestedImage": q["suggestedImage"],
        "docsAnswer": (e or {}).get("docsAnswer"),
        "etTotal": et_total,
        "community": (
            [[v["answer"], v["percent"]] for v in q["votes"]] if et_total else []
        ),
        # The importer's synopsis of the discussion thread; plain text.
        "communitySummary": q.get("communitySummary"),
        "oursTotal": ours_total,
        "ours": (
            [[a, int(js_round(n / ours_total * 100))] for a, n in ours.items()]
            if ours_total
            else []
        ),
        "sources": (e or {}).get("sources", []),
        "note": next(
            (n["text"] for n in state["notes"] if n["questionId"] == q["id"]), ""
        ),
        "flagged": rules.is_flagged(state, q["id"]),
        "override": override,
        "needsReview": rules.needs_review(q, state),
    }
