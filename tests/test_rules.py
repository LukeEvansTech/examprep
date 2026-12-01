# pylint: disable=missing-function-docstring
"""The cases of ``resolve.test.ts`` and ``logic.test.ts`` with their expected values."""

from examprep import rules
from examprep.resolve import resolve


def q(**over):
    base = {
        "id": "1",
        "number": 1,
        "topic": "",
        "kind": "single",
        "stemHtml": "",
        "images": [],
        "choices": [],
        "pick": 1,
        "suggested": "D",
        "suggestedImage": None,
        "votes": [],
        "discussionId": None,
    }
    return {**base, **over}


def e(**over):
    base = {
        "id": "1",
        "explanation": "",
        "docsAnswer": "D",
        "docsVerdict": "agrees",
        "sources": [],
        "review": "unreviewed",
    }
    return {**base, **over}


def bq(qid, topic, **over):
    base = {
        **q(id=qid, number=int(qid), topic=topic, suggested="A"),
        "enrichment": None,
        "resolved": {
            "answer": "A",
            "items": None,
            "basis": "suggested",
            "disputed": False,
        },
    }
    return {**base, **over}


def empty():
    return {
        "session": None,
        "results": [],
        "answers": [],
        "srs": [],
        "overrides": [],
        "notes": [],
        "flags": [],
        "reviews": [],
        "ourVotes": {},
    }


def answer(qid, correct, at):
    return {
        "id": f"{qid}-{at}",
        "questionId": qid,
        "exam": "x",
        "mode": "study",
        "given": "A" if correct else "B",
        "correct": correct,
        "at": at,
    }


def summary(r):
    return [r["answer"], r["basis"], r["disputed"]]


def test_three_votes_community_wins():
    r = resolve(
        q(votes=[{"answer": "A", "percent": 100, "votes": 3}]),
        e(docsAnswer="A", docsVerdict="disagrees"),
    )
    assert summary(r) == ["A", "community", False]


def test_split_under_70_is_disputed():
    votes = [
        {"answer": "A", "percent": 60, "votes": 3},
        {"answer": "B", "percent": 40, "votes": 2},
    ]
    r = resolve(q(votes=votes), e(docsAnswer="A"))
    assert [r["answer"], r["disputed"]] == ["A", True]


def test_votes_against_the_docs_are_disputed():
    r = resolve(
        q(votes=[{"answer": "A", "percent": 100, "votes": 4}]), e(docsAnswer="D")
    )
    assert [r["answer"], r["disputed"]] == ["A", True]


def test_few_votes_docs_agree_with_suggested():
    r = resolve(q(votes=[{"answer": "A", "percent": 100, "votes": 2}]), e())
    assert summary(r) == ["D", "suggested+docs", False]


def test_few_votes_docs_disagree():
    assert summary(resolve(q(), e(docsAnswer="CA", docsVerdict="disagrees"))) == [
        "AC",
        "docs",
        True,
    ]


def test_no_enrichment_is_suggested():
    assert resolve(q())["basis"] == "suggested"


def test_hotspot_docs_override_only_disputed_items():
    interactive = {
        "type": "hotspot",
        "items": [
            {"label": "1", "options": ["x", "y"], "answer": "x", "docsAnswer": "y"},
            {"label": "2", "options": ["a", "b"], "answer": "a"},
        ],
    }
    r = resolve(
        q(kind="hotspot", suggested=None),
        e(docsAnswer=None, docsVerdict="disagrees", interactive=interactive),
    )
    assert [r["items"], r["disputed"]] == [["y", "a"], True]


def test_toggle_pick():
    single, two = bq("1", "t"), bq("2", "t", pick=2)
    assert rules.toggle_pick(single, "A", "C") == "C"
    assert rules.toggle_pick(two, "", "C") == "C"
    assert rules.toggle_pick(two, "C", "A") == "AC"
    assert rules.toggle_pick(two, "AC", "B") == "AC"
    assert rules.toggle_pick(two, "AC", "A") == "C"


def test_topic_stats_use_the_latest_attempt():
    qs = [bq("1", "T1"), bq("2", "T1"), bq("3", "T2")]
    s = empty()
    s["answers"] = [
        answer("1", False, "2026-10-08T01:00:00Z"),
        answer("1", True, "2026-10-08T02:00:00Z"),
        answer("2", False, "2026-10-08T01:00:00Z"),
    ]
    assert rules.topic_stats(qs, s) == [
        {"topic": "T1", "total": 2, "seen": 2, "correct": 1},
        {"topic": "T2", "total": 1, "seen": 0, "correct": 0},
    ]
    st = rules.stats(qs, s)
    assert [st["seen"], st["correct"], st["weak"]] == [2, 1, 1]


def test_weak_spots_and_override():
    qs = [bq("1", "T"), bq("2", "T"), bq("3", "T")]
    s = empty()
    s["answers"] = [
        answer("1", False, "2026-10-08T01:00:00Z"),
        answer("2", True, "2026-10-08T01:00:00Z"),
    ]
    s["flags"] = [{"questionId": "3", "flagged": True, "at": "2026-10-08T01:00:00Z"}]
    assert [
        x["id"]
        for x in rules.pick_questions(qs, s, {"mode": "weak", "order": "number"})
    ] == ["1", "3"]
    s["overrides"] = [{"questionId": "1", "answer": "B", "at": "2026-10-08T01:00:00Z"}]
    assert rules.is_correct(qs[0], s, "B") is True
    assert rules.is_correct(qs[0], s, "A") is False


def test_unreviewed_hotspot_is_left_out_until_reviewed():
    enrichment = {
        "id": "9",
        "explanation": "",
        "docsAnswer": None,
        "docsVerdict": "agrees",
        "sources": [],
        "review": "unreviewed",
        "interactive": {
            "type": "hotspot",
            "items": [{"label": "x", "options": ["a", "b"], "answer": "a"}],
        },
    }
    hs = bq("9", "T", kind="hotspot", enrichment=enrichment)
    s = empty()
    assert not rules.pick_questions([hs], s, {"mode": "study"})
    s["reviews"] = [
        {"questionId": "9", "status": "reviewed", "at": "2026-10-08T01:00:00Z"}
    ]
    assert len(rules.pick_questions([hs], s, {"mode": "study"})) == 1


def test_image_only_without_transcription_never_enters_practice():
    bare = bq("7", "T", kind="hotspot", suggested=None, suggestedImage="x.png")
    assert not rules.pick_questions([bare], empty(), {"mode": "exam"})


def test_reconcile_keeps_the_position():
    bank = {"questions": [{"id": "b"}, {"id": "c"}]}
    assert rules.reconcile({"ids": ["a", "b", "c"], "index": 1}, bank) == {
        "ids": ["b", "c"],
        "index": 0,
    }
    assert rules.reconcile({"ids": ["a", "b", "x"], "index": 2}, bank) == {
        "ids": ["b"],
        "index": 0,
    }
    same = {"ids": ["b", "c"], "index": 1}
    assert rules.reconcile(same, bank) is same
