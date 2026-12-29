# pylint: disable=missing-function-docstring,wrong-import-order
"""The cost and results of preparing many sessions or grading a whole exam."""

import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from examprep import offline, play, rules, store
from examprep.db import open_db

NOW = datetime(2026, 11, 1, tzinfo=UTC)


class Counted(list):
    """Count visits to rows, independent of the machine running the tests."""

    def __init__(self, rows):
        super().__init__(rows)
        self.visits = 0

    def __iter__(self):
        for row in super().__iter__():
            self.visits += 1
            yield row


def questions(count):
    return [
        {
            "id": str(i),
            "number": i,
            "topic": str(i // 16),
            "kind": "single",
            "resolved": {"answer": "A", "items": None},
        }
        for i in range(count)
    ]


@pytest.mark.parametrize("count", [32, 320])
def test_grading_keeps_order_and_reads_the_previous_cards_once(tmp_path, count):
    bank = {"questions": questions(count)}
    ids = [q["id"] for q in bank["questions"]]
    session = {
        "id": "full",
        "exam": "ex",
        "mode": "exam",
        "given": dict.fromkeys(ids, "A"),
    }
    db = open_db(tmp_path / "cards.db")
    with db.tx() as c:
        ctx = play.Ctx(c, 1, "ex", bank, store.state(store.Conn(c), 1, "ex"), NOW)
        # Older cards will move. The last one has already been answered more recently.
        play.grade(ctx, {**session, "id": "old"}, ids[::2], NOW - timedelta(days=1))
        play.grade(ctx, {**session, "id": "later"}, ids[-1:], NOW + timedelta(days=1))
        cards = Counted(ctx.state["srs"])
        ctx.state["srs"] = cards
        latest = cards[-1]
        assert play.grade(ctx, session, ids, NOW)
        assert cards.visits == len(cards)
        graded = ctx.state["srs"]
        assert graded[0] == latest
        assert [r["questionId"] for r in graded[1:]] == ids[:-1]
        assert [r["card"]["reps"] for r in graded[1:]] == [
            2 if i % 2 == 0 else 1 for i in range(count - 1)
        ]
        assert not play.grade(ctx, session, ids, NOW)
        assert ctx.state["srs"] == graded
        saved = store.state(store.Conn(c), 1, "ex")["srs"]
        assert sorted(saved, key=lambda r: r["questionId"]) == sorted(
            graded, key=lambda r: r["questionId"]
        )


@pytest.mark.parametrize("topics", [2, 20])
def test_offline_picks_match_individual_sessions_with_one_bank_pass(
    monkeypatch, topics
):
    qs = questions(topics * 16)
    qs.append({"id": "pending", "topic": "empty", "kind": "hotspot"})
    state = {
        "reviews": [],
        "flags": [{"questionId": "5", "flagged": True}],
        "answers": [{"questionId": "4", "correct": False, "at": "2026-01-01"}],
        "srs": [
            {"questionId": str(i), "due": "2026-01-01" if i % 16 == 0 else "2027-01-01"}
            for i in range(0, len(qs) - 1, 8)
        ],
    }
    rng = random.Random(7)
    expected = {}
    for start, (mode, order) in offline.STARTS.items():
        for topic in ["", *sorted({q["topic"] for q in qs})]:
            opts = {"mode": mode, "order": order, "topic": topic}
            picked = rules.pick_questions(qs, state, opts, NOW, rng)
            expected[start, topic] = [q["id"] for q in picked]
    assert len(expected["srs", "1"]) == 10
    assert expected["srs", "1"][0] == "16"
    assert set(expected["weak", ""]) == {"4", "5"}
    assert expected["study", "empty"] == []

    calls = []
    playable = rules.playable

    def counted(q, st):
        calls.append(q["id"])
        return playable(q, st)

    monkeypatch.setattr(rules, "playable", counted)
    counted_state = {key: Counted(rows) for key, rows in state.items()}
    ctx = SimpleNamespace(bank={"questions": qs}, state=counted_state, now=NOW)
    starts = offline.picks(ctx, SimpleNamespace(rng=random.Random(7)))["starts"]
    assert {
        (s["start"], t["topic"]): t["ids"] for s in starts for t in s["topics"]
    } == expected
    assert len(calls) == len(qs)
    for key in ("flags", "answers", "srs"):
        assert counted_state[key].visits <= 2 * len(state[key])
