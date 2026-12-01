"""The answer rule: enough votes decide, otherwise the suggested answer, checked against the docs.

Port of ``shared/resolve.ts``. Questions and enrichments are the bank's JSON shapes (dicts).
"""

from __future__ import annotations

from typing import Any

from examprep.jsx import sort_chars

MIN_VOTES = 3
DISPUTE_PCT = 70


def _letters(s: str) -> str:
    return "".join(sort_chars(s))


def resolve(q: dict[str, Any], e: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide the correct answer and why."""
    e = e or {}
    interactive = e.get("interactive")
    if interactive is not None:
        disagree = e.get("docsVerdict") == "disagrees"
        verdict = e.get("docsVerdict")
        return {
            "answer": None,
            "items": [
                (disagree and i.get("docsAnswer")) or i["answer"]
                for i in interactive["items"]
            ],
            "basis": (
                "docs"
                if disagree
                else "suggested+docs" if verdict == "agrees" else "suggested"
            ),
            "disputed": disagree,
        }

    votes = q["votes"]
    if sum(v["votes"] for v in votes) >= MIN_VOTES:
        top = votes[0]
        for v in votes[1:]:
            if v["percent"] > top["percent"]:
                top = v
        docs = e.get("docsAnswer")
        clash = bool(docs) and _letters(str(docs)) != _letters(top["answer"])
        return {
            "answer": _letters(top["answer"]),
            "items": None,
            "basis": "community",
            "disputed": top["percent"] < DISPUTE_PCT or clash,
        }

    if e.get("docsVerdict") == "disagrees" and e.get("docsAnswer"):
        return {
            "answer": _letters(e["docsAnswer"]),
            "items": None,
            "basis": "docs",
            "disputed": True,
        }
    suggested = q.get("suggested")
    return {
        "answer": _letters(suggested) if suggested else None,
        "items": None,
        "basis": "suggested+docs" if e.get("docsVerdict") == "agrees" else "suggested",
        "disputed": False,
    }
