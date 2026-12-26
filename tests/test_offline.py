# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""Studying without a connection: what the phone keeps, and the answers it sends later."""

import copy
from datetime import timedelta

import pytest
from examprep import store, words
from test_phone import BANK, CODE, World, check, ok

AT = f"/exams/{CODE}"


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def layouts(w):
    kept = ok(w.get(f"{AT}/offline/questions"))["questions"]
    return {q["id"]: q["layout"] for q in kept}


def send(w, qid, picks, sid="phone-1", mode="study", age=0, **more):
    body = {"mode": mode, "layout": layouts(w)[qid], "picks": picks, "age": age, **more}
    return w.put(f"{AT}/answers/{sid}/{qid}", body)


def listed(w, start, topic=""):
    starts = ok(w.get(f"{AT}/offline/picks"))["starts"]
    one = next(s for s in starts if s["start"] == start)
    return next(t["ids"] for t in one["topics"] if t["topic"] == topic)


def test_what_the_phone_keeps_matches_its_fixtures(w):
    check("offline-questions", ok(w.get(f"{AT}/offline/questions")))
    check("offline-picks", ok(w.get(f"{AT}/offline/picks")))


def test_a_kept_question_is_the_one_a_session_shows_once_revealed(w):
    kept = {q["id"]: q for q in ok(w.get(f"{AT}/offline/questions"))["questions"]}
    assert set(kept) == {"enb-1", "enb-2", "enb-3", "enb-4"}  # enb-5 waits for review
    s = w.start("study-number")
    for i, qid in enumerate(s["study"]["ids"]):
        s = ok(w.move(s, "go", to=i))
        shown = ok(w.move(s, "show", qid=qid))
        s, q = shown, shown["question"]
        want = {k: v for k, v in kept[qid].items() if k != "layout"}
        assert q == want


def test_the_picks_are_what_each_start_asks(w):
    assert listed(w, "study-number") == ["enb-1", "enb-2", "enb-3", "enb-4"]
    assert listed(w, "study-number", "Topic 2, Routing") == ["enb-3", "enb-4"]
    assert sorted(listed(w, "study")) == ["enb-1", "enb-2", "enb-3", "enb-4"]
    assert listed(w, "weak") == []
    ok(send(w, "enb-3", [1]))
    assert listed(w, "weak") == ["enb-3"]
    assert "enb-3" not in listed(w, "srs")  # not due again yet
    w.now += timedelta(days=30)
    assert listed(w, "srs")[0] == "enb-3"


@pytest.mark.parametrize(
    "qid, picks, given, correct",
    [
        ("enb-1", [1], "B", 1),
        ("enb-1", [0], "A", 0),
        ("enb-1", [], "", 0),
        ("enb-2", [2, 0], "AC", 1),
        ("enb-2", [0], "A", 0),
        ("enb-4", [0, 0], "OSPF\x1f0", 1),
        ("enb-4", [0, -1], "OSPF\x1f", 0),
        ("enb-4", [-1, -1], "", 0),
    ],
)
def test_a_late_answer_is_graded_here_and_counted_once(w, qid, picks, given, correct):
    w.now += timedelta(hours=3)
    assert ok(send(w, qid, picks, age=3600)) == {"counted": True}
    once = w.stored()
    [row] = once["answers"]
    assert (row["id"], row["given"], row["correct"]) == (
        f"phone-1:{qid}",
        given,
        correct,
    )
    assert row["at"] == "2026-01-02T11:00:00.000Z" and row["mode"] == "study"
    assert once["srs"][0]["at"] == row["at"]
    assert ok(send(w, qid, picks, age=3600)) == {"counted": False}
    assert w.stored() == once


def test_a_late_answer_reads_as_the_same_answer_given_online(w):
    online = w.start("study-number")
    ok(w.move(online, "pick", qid="enb-1", letter="B"))
    here = w.stored()
    ok(w.post(f"{AT}/reset", {"seen": ok(w.get(AT))["reset"]["seen"]}))
    w.now += timedelta(hours=1)
    ok(send(w, "enb-1", [1]))
    late = w.stored()
    assert late["answers"][0]["given"] == here["answers"][0]["given"]
    assert late["answers"][0]["correct"] == here["answers"][0]["correct"] == 1


@pytest.mark.parametrize(
    "qid, picks",
    [
        ("enb-1", [4]),
        ("enb-1", [-1]),
        ("enb-1", [0, 1]),
        ("enb-2", [0, 0]),
        ("enb-4", [0]),
        ("enb-4", [0, 2]),
    ],
)
def test_choices_the_question_does_not_have_are_422(w, qid, picks):
    before = w.stored()
    assert send(w, qid, picks).status_code == 422
    assert w.stored() == before


def test_a_question_whose_choices_changed_is_refused_and_other_changes_are_not(w):
    seen = layouts(w)
    bank = copy.deepcopy(BANK)
    bank["questions"][0]["choices"].reverse()
    bank["questions"][2]["votes"] = [{"answer": "A", "votes": 2, "percent": 100}]
    del bank["questions"][3]
    with w.db.tx() as c:
        store.import_bank(c, bank, "2026-01-02T08:30:00.000Z")
    r = send(w, "enb-1", [1], layout=seen["enb-1"])
    assert r.status_code == 409 and "changed" in r.json()["error"]
    body = {"mode": "study", "layout": seen["enb-4"], "picks": [0, 0], "age": 0}
    assert w.put(f"{AT}/answers/phone-1/enb-4", body).status_code == 404
    assert ok(send(w, "enb-3", [0], layout=seen["enb-3"])) == {"counted": True}


def test_an_answer_from_before_a_reset_is_dropped(w):
    w.now += timedelta(hours=2)
    ok(w.post(f"{AT}/reset", {"seen": ok(w.get(AT))["reset"]["seen"]}))
    before = w.stored()
    assert ok(send(w, "enb-1", [1], age=3600)) == {"counted": False}
    assert w.stored() == before
    w.now += timedelta(hours=2)
    assert ok(send(w, "enb-1", [1], age=3600)) == {"counted": True}


def test_an_older_answer_is_history_and_does_not_move_a_newer_card(w):
    w.now += timedelta(days=2)
    ok(send(w, "enb-1", [1], sid="phone-2"))
    card = w.stored()["srs"]
    assert ok(send(w, "enb-1", [0], sid="phone-1", age=86400)) == {"counted": True}
    assert w.stored()["srs"] == card
    assert len(w.stored()["answers"]) == 2


def test_an_open_study_session_takes_the_answer_as_its_own(w):
    s = w.start("study-number")
    assert s["study"] == {
        "mode": "study",
        "ids": ["enb-1", "enb-2", "enb-3", "enb-4"],
        "answers": [],
    }
    ok(send(w, "enb-1", [1], sid=s["sid"]))
    ok(send(w, "enb-4", [0, -1], sid=s["sid"]))
    now = w.session()
    assert now["position"] == "4 / 4" and now["question"]["revealed"]
    assert now["study"]["answers"] == [
        {"id": "enb-1", "picks": [1], "checked": True},
        {"id": "enb-4", "picks": [0, -1], "checked": True},
    ]
    assert ok(w.move(s | {"seen": now["seen"]}, "finish"))["results"]["right"] == 1


def test_a_session_of_the_phones_own_leaves_the_open_one_alone(w):
    s = w.start("study-number")
    ok(send(w, "enb-1", [1]))
    assert w.session() == s


def test_an_exam_takes_no_late_answers(w):
    s = w.start("exam", count=3)
    assert s["study"] is None
    qid = s["question"]["id"]
    before = w.stored()
    picks = [0, 0] if qid == "enb-4" else [0]
    assert send(w, qid, picks, sid=s["sid"]).status_code == 422
    assert send(w, qid, picks, mode="exam").status_code == 422
    assert w.stored() == before
    done = ok(w.move(s, "finish"))
    ok(w.move(done, "done"))
    assert send(w, qid, picks, sid=s["sid"]).status_code == 422


def test_an_answer_is_refused_from_another_site_or_without_its_parts(w):
    url = f"/api/v1{AT}/answers/phone-1/enb-1"
    body = {
        "mode": "study",
        "layout": layouts(w)["enb-1"],
        "picks": [1],
        "age": 0,
    }
    r = w.client.put(url, json=body, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    for bad in ({"age": -1}, {"picks": "B"}, {"seen": "x"}):
        assert w.client.put(url, json=body | bad).status_code == 422
    assert w.put(f"{AT}/answers/a%20b/enb-1", body).status_code == 422
    assert w.put("/exams/none-1/answers/phone-1/enb-1", body).status_code == 404
    assert not w.stored()["answers"]


def test_the_exam_says_when_what_the_phone_keeps_is_old(w):
    def now():
        return ok(w.get(AT))["offline"]

    first = now()
    ok(send(w, "enb-1", [1]))
    second = now()
    assert second["questions"] == first["questions"]
    assert second["picks"] != first["picks"]
    assert now() == second  # the same until something changes
    w.now += timedelta(days=30)  # the card falls due
    assert now()["picks"] != second["picks"]
    ok(w.put(f"{AT}/questions/enb-1/note", {"seen": "", "text": "Mine"}))
    assert now()["questions"] != first["questions"]
    third = now()
    ok(w.put(f"{AT}/questions/enb-1/flag", {"flagged": True}))
    assert (
        now()["questions"] == third["questions"]
    )  # the player shows no flag once revealed
    bank = copy.deepcopy(BANK)
    bank["questions"][0]["votes"] = [{"answer": "C", "votes": 9, "percent": 100}]
    with w.db.tx() as c:
        store.import_bank(c, bank, "2026-01-02T08:30:00.000Z")
    assert (
        now()["questions"] != third["questions"]
    )  # the file's own import date is the same


def test_a_late_answer_never_moves_the_open_session_back(w):
    s = w.start("study-number")
    s = ok(w.move(s, "go", to=3))
    ok(send(w, "enb-1", [1], sid=s["sid"], age=60))
    assert w.session()["position"] == "4 / 4"


def test_a_session_with_a_question_since_changed_is_not_carried_on_offline(w):
    s = w.start("study-number")
    ok(w.move(s, "pick", qid="enb-1", letter="B"))
    bank = copy.deepcopy(BANK)
    bank["questions"][0]["choices"].reverse()
    with w.db.tx() as c:
        store.import_bank(c, bank, "2026-01-02T08:30:00.000Z")
    assert w.session()["study"] is None


def test_diagram_descriptions_reach_live_and_saved_choices(w, monkeypatch):
    bank = copy.deepcopy(BANK)
    choices = bank["questions"][0]["choices"]
    choices[0]["html"] = '<img src="shape.png" alt="A triangle">'
    choices[1]["html"] = '<img src="other.png" alt="">'
    with w.db.tx() as c:
        store.import_bank(c, bank, "2026-01-02T08:30:00.000Z")

    def saved():
        return ok(w.get(f"{AT}/offline/questions"))["questions"][0]["choices"]

    live = w.start("study-number")["question"]["choices"]
    page = ok(w.get(f"{AT}/questions/enb-1"))["choices"]
    for answers in (live, page, saved()):
        assert 'alt="A triangle"' in answers[0]["html"]
        assert words.UNDESCRIBED_IMAGE in answers[1]["html"]

    before = ok(w.get(AT))["offline"]["questions"]
    monkeypatch.setattr(words, "UNDESCRIBED_IMAGE", "Diagram without words")
    assert ok(w.get(AT))["offline"]["questions"] != before
    assert "Diagram without words" in saved()[1]["html"]
