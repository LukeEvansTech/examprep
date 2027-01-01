# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The Reports page and ``/api/v1/reports``: one person's figures across exams.

The exams, topics and every figure below are made up: no real exam content. ``ANN`` studies two
invented exams beside the one ``test_phone`` imports and never opens; ``BEN`` has a few rows of
their own, and ``CAT`` has none.
"""

import json
from datetime import UTC, datetime

import pytest
from examprep import play_web, reports
from test_phone import World, check, ok

NOW = datetime(
    2026, 3, 18, 12, 0, tzinfo=UTC
)  # a Wednesday; London is on GMT until the 29th
ANN, BEN, CAT = 1, 2, 3
A1, A2, B1 = "Topic 1, Addressing", "Topic 2, Routing", "Topic 1, Volumes"


def at(day, time="10:00"):
    return f"2026-{day}T{time}:00.000Z"


# Two exams played, with an archived question, an old pass mark and an unreadable card.
ROWS = {
    "users": [(BEN, "test", "ben", "Ben"), (CAT, "test", "cat", "Cat")],
    "exams": [
        (
            "exa-100",
            {
                "code": "exa-100",
                "title": "Example Exam A",
                "settings": {"passPct": 70},
            },
        ),
        (
            "exb-200",
            {
                "code": "exb-200",
                "title": "Example Exam B",
                "settings": {"passPct": 80},
            },
        ),
    ],
    "questions": [(f"exa-{n}", n, A1 if n < 6 else A2, n == 9) for n in range(1, 10)]
    + [(f"exb-{n}", n, B1, False) for n in range(1, 7)],
    # (person, question, right, day)
    "answers": [
        (ANN, "exa-1", 0, "02-03"),
        (ANN, "exa-1", 0, "02-10"),
        (ANN, "exa-1", 1, "03-03"),
        (ANN, "exa-2", 0, "02-03"),
        (ANN, "exa-2", 0, "02-10"),
        (ANN, "exa-2", 0, "03-03"),
        (ANN, "exa-3", 1, "02-03"),
        (ANN, "exa-4", 0, "02-10"),
        (ANN, "exa-5", 1, "03-03"),
        (ANN, "exa-6", 0, "03-10"),
        (
            ANN,
            "exa-9",
            1,
            "02-03",
        ),  # archived since: in the weeks, out of the counts
        (ANN, "exb-1", 0, "03-10"),
        (ANN, "exb-2", 0, "03-10"),
        (ANN, "exb-3", 0, "03-10"),
        (ANN, "exb-4", 0, "03-10"),
        (ANN, "exb-5", 1, "03-10"),
        (BEN, "exb-6", 1, "03-10"),
        (BEN, "exb-6", 0, "03-11"),
        (BEN, "exb-6", 0, "03-12"),
    ],
    # (id, person, exam, day, total, right)
    "results": [
        (
            "r1",
            ANN,
            "exa-100",
            "02-04",
            5,
            2,
        ),  # 40%, a pass at the mark it was sat under
        ("r2", ANN, "exa-100", "02-20", 7, 4),  # 57.14%: plotted exactly, said whole
        ("r3", ANN, "exa-100", "03-12", 5, 4),
        ("r4", ANN, "exb-200", "03-11", 4, 3),
        ("r5", ANN, "exb-200", "03-12", 0, 0),  # no questions: no percent to show
        ("r6", BEN, "exb-200", "03-13", 10, 9),
    ],
    # (person, question, due)
    "srs": [
        (ANN, "exa-1", at("03-10", "09:00")),
        (ANN, "exa-2", at("03-18", "11:59")),
        (ANN, "exa-3", at("03-18", "18:00")),
        (ANN, "exa-4", at("03-20", "08:00")),
        (ANN, "exa-5", at("03-20", "23:30")),
        (ANN, "exa-9", at("03-01")),  # archived: no session serves it
        (
            ANN,
            "exb-1",
            at("03-29", "23:30"),
        ),  # 00:30 on the 30th in London, on BST by then
        (ANN, "exb-2", at("03-31")),
        (ANN, "exb-3", at("04-01")),  # past the fortnight
        (ANN, "exb-4", "soon"),  # unreadable: never due
        (
            ANN,
            "exb-5",
            "2999-01-01T00:00:00.000Z",
        ),  # a lifetime off, and still scheduled
        (BEN, "exb-6", at("03-17")),
    ],
}


def exam_of(qid):
    return "exa-100" if qid.startswith("exa") else "exb-200"


def seed(db):
    with db.tx() as c:
        c.executemany(
            "INSERT INTO users (id, issuer, subject, name) VALUES (?, ?, ?, ?)",
            ROWS["users"],
        )
        c.executemany(
            "INSERT INTO exams VALUES (?, ?, ?)",
            ((code, json.dumps(meta), at("01-02")) for code, meta in ROWS["exams"]),
        )
        c.executemany(
            "INSERT INTO questions VALUES (?, ?, ?, ?, ?)",
            (
                (qid, exam_of(qid), n, json.dumps({"number": n, "topic": topic}), gone)
                for qid, n, topic, gone in ROWS["questions"]
            ),
        )
        c.executemany(
            "INSERT INTO answers VALUES (?, ?, ?, ?, 'study', 'A', ?, ?)",
            (
                (f"a{i}", who, qid, exam_of(qid), right, at(day))
                for i, (who, qid, right, day) in enumerate(ROWS["answers"])
            ),
        )
        c.executemany(
            "INSERT INTO results VALUES (?, ?, ?, ?, ?, ?, 600)",
            (
                (rid, who, code, at(day), total, right)
                for rid, who, code, day, total, right in ROWS["results"]
            ),
        )
        c.execute("INSERT INTO kv (key, value) VALUES ('pass:1:r1', 40)")
        c.executemany(
            "INSERT INTO srs VALUES (?, ?, ?, '{}', ?, ?)",
            (
                (who, qid, exam_of(qid), due, at("03-01"))
                for who, qid, due in ROWS["srs"]
            ),
        )


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.now = NOW
    seed(world.db)
    return world


def built(w, who=ANN):
    with w.db.tx() as con:
        sections = reports.build(con, who, tz="Europe/London", now=NOW)
    return {s["title"]: s for s in sections}


def test_the_tiles_count_across_every_exam(w):
    tiles = built(w)["Across all exams"]["items"]
    assert tiles == [
        {"label": "Questions seen", "value": "11 of 19", "note": "58%"},
        {"label": "Last-try accuracy", "value": "36%", "note": "4 of 11 right"},
        {"label": "Timed exams", "value": "4", "note": "2 passed"},
        {"label": "Due for review", "value": "2", "note": "of 9 scheduled"},
    ]


def test_readiness_has_a_row_for_each_exam_started(w):
    s = built(w)["Readiness by exam"]
    assert s["head"] == [
        "Exam",
        "Seen",
        "Right",
        "Last exam",
        "Pass mark",
        "Result",
        "Due",
    ]
    assert s["rows"] == [
        [
            "EXA-100",
            "6 of 8 (75%)",
            "3 of 6 (50%)",
            "80%",
            "70%",
            "Pass",
            "2",
        ],
        [
            "EXB-200",
            "5 of 6 (83%)",
            "1 of 5 (20%)",
            "75%",
            "80%",
            "Fail",
            "0",
        ],
    ]
    assert s["note"].startswith("Covers 2 of 3 exams:")


def test_scores_chart_each_exam_with_two_timed_results(w):
    s = built(w)["Timed exam scores"]
    (one,) = s["panels"]  # Exam B has one result with a percent: no chart
    assert one["title"] == "EXA-100"
    assert [(p["at"], p["value"]) for p in one["points"]] == [
        ("2026-02-04T10:00:00Z", 40.0),
        ("2026-02-20T10:00:00Z", pytest.approx(400 / 7)),  # exact: 57% only in words
        ("2026-03-12T10:00:00Z", 80.0),
    ]
    # the first was sat under a mark of 40, so each point says its own outcome
    assert [p["label"] for p in one["points"][:2]] == [
        "4 Feb 2026 · 40% · 2 of 5 · Passed · pass mark 40%",
        "20 Feb 2026 · 57% · 4 of 7 · Failed · pass mark 70%",
    ]
    assert one["refs"] == [
        {"label": "Latest pass mark", "value": 70.0, "valueLabel": "70"}
    ]
    assert one["sentence"] == (
        "80% in the latest of 3 timed exams (4 of 5 right), a pass against the pass mark"
        " of 70%. An earlier exam had another pass mark: each point says its own."
    )
    assert "Shows 1 of 2 exams with a timed result kept" in s["note"]


def test_weakest_topics_leave_out_a_topic_with_few_answers(w):
    s = built(w)["Weakest topics"]
    assert [(r["label"], r["value"], r["text"], r["share"]) for r in s["rows"]] == [
        ("EXB-200 · Volumes", 80, "80% · 4 of 5", 0.8),
        ("EXA-100 · Addressing", 40, "40% · 2 of 5", 0.4),
    ]
    assert "at least 5 questions answered: 2 of 3 topics answered in." in s["note"]


def test_activity_counts_answers_in_whole_weeks(w):
    (one,) = built(w)["Answers each week"]["panels"]
    assert [(p["at"], p["value"]) for p in one["points"]] == [
        ("2026-02-09", 3.0),
        ("2026-02-16", 0.0),
        ("2026-02-23", 0.0),
        ("2026-03-02", 3.0),
        ("2026-03-09", 6.0),
    ]
    assert (
        one["sentence"]
        == "6 answers in the last whole week, against a median of 0 a week over the 3 weeks before."
    )


def test_reviews_come_in_day_order_in_the_apps_zone(w):
    s = built(w)["Reviews coming up"]
    assert [(r["label"], r["value"]) for r in s["rows"]] == [
        ("Due now", 2),
        ("Later today", 1),
        ("Fri 20 Mar", 2),
        ("Mon 30 Mar", 1),
        ("Tue 31 Mar", 1),
    ]
    counted = "2 are due now, 5 more in the 14 days from today and 2 later."
    assert s["note"].startswith(f"Of 9 questions in spaced repetition, {counted}")


def test_most_missed_names_a_question_by_its_number(w):
    s = built(w)["Most-missed questions"]
    assert s["rows"] == [["Q2", "EXA-100", "3 of 3"], ["Q1", "EXA-100", "2 of 3"]]


def test_names_that_would_read_alike_are_told_apart(w, monkeypatch):
    monkeypatch.setattr(reports, "MIN_TOPIC", 2)
    with w.db.tx() as c:
        # a second question numbered 2, and a second topic that shortens to "Addressing"
        c.execute("UPDATE questions SET number = 2 WHERE id = 'exa-7'")
        topic = '{"topic": "Topic 9, Addressing"}'
        c.execute(
            "UPDATE questions SET data = ? WHERE id IN ('exa-1', 'exa-2')", (topic,)
        )
    s = built(w)
    assert s["Most-missed questions"]["rows"][0][0] == "Q2 (id exa-2)"
    assert [r["label"] for r in s["Weakest topics"]["rows"]] == [
        "EXB-200 · Volumes",
        "EXA-100 · Topic 9, Addressing",
        "EXA-100 · Topic 1, Addressing",
    ]


def test_a_person_with_no_answers_reads_every_sections_empty_words(w):
    sections = built(w, CAT).values()
    assert [s["empty"] for s in sections] == [
        "No question now in a bank has been answered yet.",
        "No exam has an answer to a question now in its bank yet.",
        "No exam has two timed results yet.",
        "No topic has 5 questions answered yet.",
        "No whole week of answers yet.",
        "No question is in spaced repetition yet.",
        "No question now in a bank has been answered wrong twice.",
    ]
    for s in sections:
        assert "note" not in s
        assert not (
            s.get("items")
            or s.get("rows")
            or any(p["points"] for p in s.get("panels", []))
        )


def test_each_person_is_counted_alone(w):
    ben = built(w, BEN)
    assert [i["value"] for i in ben["Across all exams"]["items"]] == [
        "1 of 19",
        "0%",
        "1",
        "1",
    ]
    assert ben["Readiness by exam"]["rows"] == [
        ["EXB-200", "1 of 6 (17%)", "0 of 1 (0%)", "90%", "80%", "Pass", "1"]
    ]
    assert ben["Most-missed questions"]["rows"] == [["Q6", "EXB-200", "2 of 3"]]
    assert "Q6" not in json.dumps(built(w, ANN))


def test_the_latest_exam_keeps_the_pass_mark_it_was_sat_under(w):
    with w.db.tx() as c:  # as an import that changed the exam's mark records it
        c.execute("INSERT INTO kv (key, value) VALUES ('pass:1:r3', 90)")
    s = built(w)
    assert s["Across all exams"]["items"][2]["note"] == "1 passed"
    assert s["Readiness by exam"]["rows"][0][3:6] == ["80%", "90%", "Fail"]
    (one,) = s["Timed exam scores"]["panels"]
    assert one["refs"][0]["value"] == 90.0
    assert "a fail against the pass mark of 90%." in one["sentence"]


def test_a_timed_exam_is_labelled_with_its_day_in_the_apps_zone(w):
    with w.db.tx() as c:  # half past midnight in London, on summer time
        c.execute("UPDATE results SET at = '2026-07-14T23:30:00.000Z' WHERE id = 'r3'")
    last = built(w)["Timed exam scores"]["panels"][0]["points"][-1]
    # sent as the instant it was, which the phone places in its own zone
    assert last["at"] == "2026-07-14T23:30:00Z"
    assert last["label"].startswith("15 Jul 2026 · 80%")


def test_rows_the_app_never_wrote_do_not_take_the_page_down(w):
    with w.db.tx() as c:
        c.execute("UPDATE exams SET meta = '{}' WHERE code = 'exa-100'")
        c.execute("UPDATE exams SET meta = 'not json' WHERE code = 'exb-200'")
        c.execute("UPDATE questions SET data = 'not json' WHERE id = 'exb-1'")
        c.execute("UPDATE questions SET data = '{}' WHERE id = 'exb-2'")
        c.execute("UPDATE results SET at = 'then' WHERE id = 'r2'")
    s = built(w)
    # no pass mark to set the score against
    assert s["Readiness by exam"]["rows"][0][3:6] == ["80%", "—", "—"]
    assert s["Timed exam scores"]["panels"][0]["refs"] == []
    assert s["Weakest topics"]["rows"][0]["label"] == "EXA-100 · Addressing"


def test_the_page_and_the_phone_are_given_the_same_sections(w):
    page = w.client.get("/reports")
    assert page.status_code == 200
    assert '<a href="/reports" aria-current="page">Reports</a>' in page.text
    assert "Readiness by exam" in page.text and "the pass mark of 70%." in page.text
    answer = ok(w.get("/reports"))
    assert answer["generated"] == "2026-03-18T12:00:00Z"
    assert answer["sections"] == page.context["sections"] == list(built(w).values())
    check("reports", answer)


def test_both_routes_answer_for_the_person_asking_alone(w, monkeypatch):
    ann = ok(w.get("/reports"))["sections"]
    assert ann == list(built(w, ANN).values())
    monkeypatch.setattr(play_web, "USER_ID", BEN)
    ben = ok(w.get("/reports"))["sections"]
    assert ben == list(built(w, BEN).values()) != ann
    page = w.client.get("/reports")
    assert page.context["sections"] == ben
    assert "1 of 6 (17%)" in page.text and "6 of 8 (75%)" not in page.text


def test_the_tab_sits_before_notifications(w):
    home = w.client.get("/").text
    assert 0 < home.index('href="/reports"') < home.index('href="/notifications"')
