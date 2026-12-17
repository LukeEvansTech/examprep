# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""Re-imports of the synthetic bank while a phone or a web form still holds old choices."""

from copy import deepcopy
from datetime import timedelta

import pytest
from examprep import play, store
from test_phone import BANK, CODE, HOME, KEY, World, choices, ok


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def upload(w, bank):
    return w.client.put(
        f"/api/exams/{CODE}", json=bank, headers={"Authorization": f"Bearer {KEY}"}
    )


def test_old_positions_fail_after_reimport_but_the_open_session_can_continue(w):
    s = ok(w.move(w.start(), "go", to=3))
    s = ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
    bank = deepcopy(BANK)
    ok(upload(w, bank))
    assert w.session()["seen"] == s["seen"]  # an identical import
    items = bank["questions"][3]["enrichment"]["interactive"]["items"]
    items[0]["options"].reverse()
    ok(upload(w, bank))
    before = w.stored()
    response = w.move(s, "pick", qid="enb-4", item=[0, 0])
    assert response.status_code == 409
    for seen in (s["seen"], ""):
        form = {"sid": s["sid"], "seen": seen, "qid": "enb-4", "opt": "0.0"}
        page = w.client.post(
            f"/x/{CODE}/play/pick",
            data=form,
            headers={"origin": HOME},
            follow_redirects=False,
        )
        assert page.status_code == 303
    assert w.stored() == before
    refreshed = w.session()
    assert refreshed["sid"] == s["sid"]
    assert response.json()["current"]["version"] == refreshed["seen"] != s["seen"]
    options = refreshed["question"]["interactive"]["items"][0]["options"]
    assert [o["text"] for o in options if o["chosen"]] == ["OSPF"]
    done = ok(w.move(refreshed, "pick", qid="enb-4", item=[1, 0]))
    assert done["question"]["outcome"]["text"] == "Correct"
    assert len(w.db.all("SELECT * FROM answers")) == 1


def test_relabelled_choices_keep_a_live_pick_and_do_not_rewrite_graded_answers(w):
    with w.db.tx() as c:
        store.put_override(c, 1, "enb-2", "AC", play.stamp(w.now))
    s = ok(w.move(w.start(), "pick", qid="enb-1", letter="B"))
    graded = w.stored()["answers"]
    s = ok(w.move(s, "go", to=1))
    s = ok(w.move(s, "pick", qid="enb-2", letter="A"))
    bank = deepcopy(BANK)
    q = bank["questions"][1]
    q["choices"] = choices("IP", "TCP", "UDP", "ARP")
    q["resolved"]["answer"] = "BC"
    ok(upload(w, bank))
    assert w.move(s, "pick", qid="enb-2", letter="C").status_code == 409
    assert w.stored()["answers"] == graded
    assert w.stored()["overrides"][0]["answer"] == "BC"
    current = w.session()
    selected = [c["letter"] for c in current["question"]["choices"] if c["chosen"]]
    assert selected == ["B"]
    current = ok(w.move(current, "pick", qid="enb-2", letter="C"))
    done = ok(w.move(current, "show", qid="enb-2"))
    assert done["question"]["outcome"]["text"] == "Correct"


def test_a_reimported_item_keeps_the_selection_for_its_label_even_at_the_same_clock_time(
    w,
):
    current = ok(w.move(w.start(), "go", to=3))
    old = ok(w.move(current, "pick", qid="enb-4", item=[0, 0]))
    bank = deepcopy(BANK)
    bank["questions"][3]["enrichment"]["interactive"]["items"].reverse()
    ok(upload(w, bank))
    moved = w.session()
    assert moved["question"]["interactive"]["items"][1]["options"][0]["chosen"]
    ok(upload(w, BANK))
    restored = w.session()
    assert restored["question"] == old["question"]
    assert len({old["seen"], moved["seen"], restored["seen"]}) == 3


def test_removed_choices_do_not_occupy_a_pick_or_grade_an_invisible_answer(w):
    s = ok(w.move(w.start(), "go", to=1))
    s = ok(w.move(s, "pick", qid="enb-2", letter="D"))
    s = ok(w.move(s, "go", to=3))
    ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
    bank = deepcopy(BANK)
    bank["questions"][1]["choices"].pop()
    items = bank["questions"][3]["enrichment"]["interactive"]["items"]
    items.reverse()
    items[1]["options"] = ["RIP"]
    ok(upload(w, bank))
    s = ok(w.move(w.session(), "pick", qid="enb-4", item=[0, 0]))
    assert not s["question"]["revealed"]
    assert not w.stored()["answers"]
    s = ok(w.move(s, "go", to=1))
    for letter in "AC":
        s = ok(w.move(s, "pick", qid="enb-2", letter=letter))
    done = ok(w.move(s, "show", qid="enb-2"))
    assert done["question"]["outcome"]["text"] == "Correct"


@pytest.mark.parametrize("field", ["stemHtml", "images", "context"])
def test_a_new_prompt_cannot_inherit_an_ungraded_pick_by_id(w, field):
    bank = deepcopy(BANK)
    if field == "context":
        s = ok(w.move(w.start(), "go", to=3))
        old = ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
        bank["questions"][3]["enrichment"]["interactive"]["context"] = "Router R2"
    else:
        s = ok(w.move(w.start(), "go", to=1))
        old = ok(w.move(s, "pick", qid="enb-2", letter="A"))
        bank["questions"][1][field] = ["new.png"] if field == "images" else "Different?"
    ok(upload(w, bank))
    current = w.session()
    assert current["sid"] == old["sid"] and current["seen"] != old["seen"]
    assert current["question"]["given"] is None
    assert w.move(old, "go", to=0).status_code == 409
    assert not w.stored()["answers"]


def test_a_missing_label_cannot_prevent_repairing_an_import(w):
    s = ok(w.move(w.start(), "go", to=3))
    ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
    with w.db.tx() as c:
        c.execute(
            "UPDATE questions SET data = json_remove(data, '$.enrichment.interactive.items[0].label') WHERE id = 'enb-4'"
        )
    ok(upload(w, BANK))
    assert w.session()["question"]["given"] is None


@pytest.mark.parametrize("change", ["replace", "prompt", "ambiguous"])
def test_an_unidentifiable_override_keeps_the_entire_previous_bank(w, change):
    with w.db.tx() as c:
        store.put_override(c, 1, "enb-1", "B", play.stamp(w.now))
    session = w.start()
    stored = w.stored()
    bank = deepcopy(BANK)
    q = bank["questions"][0]
    if change == "prompt":
        q["stemHtml"] = "Pick a public address"
    else:
        value = "10.0.0.1" if change == "ambiguous" else "new"
        q["choices"] = choices(value, "8.8.8.8", value)
    response = upload(w, bank)
    assert response.status_code == 409 and "question 1" in response.json()["error"]
    assert w.stored() == stored and w.session() == session


def test_checked_study_choices_keep_the_original_reveal_across_imports(w):
    checked = ok(w.move(w.start(), "pick", qid="enb-1", letter="B"))
    initial = w.stored()["answers"]
    path = f"/x/{CODE}/play"
    override = f"/x/{CODE}/q/enb-1/override"
    original = w.client.get(path).text
    assert f'action="{override}"' in original
    assert (
        f'name="seen" value="{checked["seen"]}"'
        in original.split(override)[1].split("</form>")[0]
    )
    assert checked["question"]["reveal"]["can_override"]
    checked["question"]["reveal"]["can_override"] = False
    assert checked["question"].pop("question_revision")
    bank = deepcopy(BANK)
    q = bank["questions"][0]
    q["choices"][1]["html"] = "<b>10.0.0.1</b>"
    ok(upload(w, bank))
    assert w.session()["question"] == checked["question"]
    q["stemHtml"] = "Pick a public address"
    q["resolved"]["answer"] = "A"
    ok(upload(w, bank))
    assert w.session()["question"] == checked["question"]
    assert w.stored()["answers"] == initial
    historical = w.client.get(path).text
    for action in ("override", "note", "flag"):
        assert f'action="/x/{CODE}/q/enb-1/{action}"' not in historical
    for seen in ("", checked["seen"], w.session()["seen"]):
        stale = w.client.post(
            override,
            data={"back": path, "seen": seen, "answer": "B"},
            headers={"origin": HOME},
        )
        assert stale.status_code == 409
    assert not w.stored()["overrides"]
    live = ok(w.get(f"/exams/{CODE}/questions/enb-1"))
    assert live["reveal"]["can_override"] and live["answer"] == "A"
    assert f'action="{override}"' in w.client.get(f"/x/{CODE}/q/enb-1").text


def test_live_study_reveal_can_still_edit_its_answer(w):
    checked = ok(w.move(w.start(), "pick", qid="enb-1", letter="B"))
    path = f"/x/{CODE}/play"
    response = w.client.post(
        f"/x/{CODE}/q/enb-1/override",
        data={"back": path, "seen": checked["seen"], "answer": "C"},
        headers={"origin": HOME},
        follow_redirects=False,
    )
    assert response.status_code == 303 and response.headers["location"] == path
    assert w.stored()["overrides"][0]["answer"] == "C"
    shown = w.session()["question"]
    assert shown["outcome"]["text"] == "Correct"
    assert shown["choices"][1]["right"] and not shown["choices"][2]["right"]


def exam_with_answer(w):
    s = w.start("exam", count=4, minutes=20)
    for i in range(s["total"]):
        s = ok(w.move(s, "go", to=i))
        if s["question"]["id"] == "enb-1":
            return ok(w.move(s, "pick", qid="enb-1", letter="B"))
    raise AssertionError("Expected question 1")


def test_an_overdue_exam_is_graded_before_the_import_changes_its_answers(w):
    exam_with_answer(w)
    deadline = play.stamp(w.now + timedelta(minutes=20))
    w.now += timedelta(hours=2)
    bank = deepcopy(BANK)
    q = bank["questions"][0]
    q["choices"] = choices("8.8.8.8", "1.1.1.1")
    q["resolved"]["answer"] = "A"
    ok(upload(w, bank))
    saved = w.stored()
    assert saved["answers"][0]["given"] == "B"
    assert saved["answers"][0]["correct"] == 1
    assert saved["results"][0]["at"] == deadline
    assert saved["results"][0]["correct"] == w.session()["results"]["right"] == 1


def test_a_finished_score_uses_the_recorded_grade_when_an_override_moves(w):
    with w.db.tx() as c:
        store.put_override(c, 1, "enb-1", "B", play.stamp(w.now))
    done = ok(w.move(exam_with_answer(w), "finish"))
    assert done["results"]["right"] == 1
    bank = deepcopy(BANK)
    bank["questions"][0]["choices"] = choices("10.0.0.1", "8.8.8.8")
    ok(upload(w, bank))
    assert w.stored()["overrides"][0]["answer"] == "A"
    row = next(r for r in done["results"]["rows"] if r["id"] == "enb-1")
    row["can_open"] = False
    assert w.session()["results"] == done["results"]


@pytest.mark.parametrize("other_exam", [False, True])
def test_a_question_id_can_only_belong_to_one_question_in_one_exam(w, other_exam):
    old = w.start()
    bank = deepcopy(BANK)
    bank["questions"][0]["choices"].reverse()
    if other_exam:
        bank["exam"]["code"] = "other-100"
    else:
        bank["questions"].append(BANK["questions"][0])
    code = bank["exam"]["code"]
    r = w.client.put(
        f"/api/exams/{code}", json=bank, headers={"Authorization": f"Bearer {KEY}"}
    )
    assert r.status_code == 400 and r.json() == {"error": "bad payload"}
    assert w.session() == old
    assert not w.db.all("SELECT * FROM exams WHERE code != ?", CODE)


def test_a_failed_import_rolls_back_the_position_change_with_the_question(w):
    old = w.start()
    bank = deepcopy(BANK)
    bank["questions"][0]["choices"].reverse()
    with pytest.raises(RuntimeError, match="rollback"), w.db.tx() as c:
        store.import_bank(c, bank, play.stamp(w.now))
        raise RuntimeError("rollback")
    assert w.session() == old


def test_web_and_phone_override_editors_reject_old_choice_letters(w):
    path = f"/x/{CODE}/q/enb-1"
    phone = f"/exams/{CODE}/questions/enb-1"
    old = ok(w.get(phone))["question_revision"]
    assert f'name="question_revision" value="{old}"' in w.client.get(path).text
    bank = deepcopy(BANK)
    bank["questions"][0]["choices"] = choices("10.0.0.1", "8.8.8.8")
    ok(upload(w, bank))
    for token in ({}, {"question_revision": old}):
        r = w.put(phone + "/override", {"seen": None, "answer": "B", **token})
        assert r.status_code == 409 and "Reload" in r.json()["error"]
        browser = w.client.post(
            path + "/override",
            data={"back": path, "answer": "B", **token},
            headers={"origin": HOME},
        )
        assert browser.status_code == 409
    assert not w.stored()["overrides"]
    current = ok(w.get(phone))["question_revision"]
    assert current != old
    done = ok(
        w.put(
            phone + "/override",
            {"seen": None, "answer": "A", "question_revision": current},
        )
    )
    assert done["reveal"]["override"] == "A"


def test_an_archived_correction_can_be_reviewed_and_cleared_before_retry(w):
    with w.db.tx() as c:
        store.put_override(c, 1, "enb-1", "B", play.stamp(w.now))
    path = f"/x/{CODE}/q/enb-1"
    checked = ok(w.move(w.start(), "pick", qid="enb-1", letter="B"))
    old = ok(w.get(f"/exams/{CODE}/questions/enb-1"))["question_revision"]
    ok(
        w.put(
            f"/exams/{CODE}/questions/enb-1/override",
            {"seen": "B", "answer": "b", "question_revision": old},
        )
    )
    assert w.session() == checked
    bank = deepcopy(BANK)
    q = bank["questions"].pop(0)
    ok(upload(w, bank))
    q["stemHtml"] = "Choose a public address"
    bank["questions"].insert(0, q)
    conflict = upload(w, bank)
    assert conflict.status_code == 409 and path in conflict.json()["error"]
    page = w.client.get(path)
    assert page.status_code == 200 and "archived" in page.text
    assert f'name="question_revision" value="{old}"' in page.text
    assert 'name="archived" value="1"' in page.text
    clear = {
        "archived": "1",
        "question_revision": old,
        "answer": "",
        "back": f"/x/{CODE}/browse",
    }
    w.now += timedelta(seconds=1)
    response = w.client.post(
        path + "/override", data=clear, headers={"origin": HOME}, follow_redirects=False
    )
    assert response.status_code == 303
    assert w.client.get(path).status_code == 404
    ok(upload(w, bank))
    assert (
        w.client.post(
            path + "/override", data=clear, headers={"origin": HOME}
        ).status_code
        == 409
    )
    assert ok(w.get(f"/exams/{CODE}/questions/enb-1"))["reveal"]["override"] is None
    assert w.session()["question"]["reveal"]["override"] == "B"


def test_expired_score_keeps_the_original_total_after_an_answer_is_archived(w):
    exam_with_answer(w)
    w.now += timedelta(hours=2)
    bank = deepcopy(BANK)
    bank["questions"].pop(0)
    ok(upload(w, bank))
    score = w.session()["results"]
    assert score["right"] == 1 and score["total"] == 4
    assert w.stored()["results"][0]["total"] == 4
    assert f"/x/{CODE}/q/enb-1" not in w.client.get(f"/x/{CODE}/play").text
    ok(upload(w, BANK))
    row = next(r for r in score["rows"] if r["id"] == "enb-1")
    assert row.pop("can_open") is False
    assert w.session()["results"] == score


def test_import_after_a_live_pick_invalidates_a_reset_from_the_same_instant(w):
    s = ok(w.move(w.start(), "go", to=1))
    ok(w.move(s, "pick", qid="enb-2", letter="A"))
    mark = ok(w.get(f"/exams/{CODE}"))["reset"]["seen"]
    bank = deepcopy(BANK)
    bank["questions"][1]["choices"] = choices("IP", "TCP", "UDP", "ARP")
    ok(upload(w, bank))
    result = w.post(f"/exams/{CODE}/reset", {"seen": mark})
    assert result.status_code == 409
    assert w.session()["question"]["given"] == "B"


def test_ambiguous_repeated_labels_cannot_carry_a_selection_to_another_item(w):
    bank = deepcopy(BANK)
    items = bank["questions"][3]["enrichment"]["interactive"]["items"]
    items[0]["label"] = items[1]["label"] = "Select"
    items[1]["options"].append("OSPF")
    ok(upload(w, bank))
    s = ok(w.move(w.start(), "go", to=3))
    ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
    before = w.session()
    bank["questions"][3]["enrichment"]["explanation"] = "New explanation"
    ok(upload(w, bank))
    assert w.session() == before
    items.reverse()
    ok(upload(w, bank))
    assert w.session()["question"]["given"] is None


@pytest.mark.parametrize("expired", [False, True])
def test_an_unrelated_malformed_question_does_not_prevent_a_bank_repair(w, expired):
    exam_with_answer(w)
    with w.db.tx() as c:
        c.execute(
            "INSERT INTO questions (id, exam, number, data) VALUES ('incomplete', ?, 100, ?)",
            (CODE, store.dumps({"id": "incomplete", "number": 100})),
        )
    if expired:
        w.now += timedelta(hours=2)
    ok(upload(w, BANK))
    assert w.session()["state"] == ("finished" if expired else "playing")


def test_a_review_cannot_approve_reused_items_under_a_different_prompt(w):
    path = f"/exams/{CODE}/review/enb-5"
    old = ok(w.get(path))["seen"]
    answer = {"action": "accept", "items": [0]}
    ok(w.post(path, {**answer, "seen": old}))
    bank = deepcopy(BANK)
    bank["questions"][4]["stemHtml"] = "Consider a different scenario"
    ok(upload(w, bank))
    current = ok(w.get(path))["seen"]
    assert current != old
    assert w.post(path, {**answer, "seen": old}).status_code == 409
    stale = w.client.post(
        f"/x/{CODE}/review/enb-5",
        data={"action": "accept", "item-0": "0", "rev": old},
        headers={"origin": HOME},
    )
    assert stale.status_code == 409
    assert w.stored()["reviews"][0]["status"] == "unreviewed"
    assert ok(w.post(path, {**answer, "seen": current}))["items"] == []


def test_same_millisecond_save_and_clear_obey_the_editors_previous_value(w):
    phone = f"/exams/{CODE}/questions/enb-1"
    browser = f"/x/{CODE}/q/enb-1"
    rev = ok(w.get(phone))["question_revision"]
    action = phone + "/override"
    saved = ok(w.put(action, {"seen": None, "answer": "B", "question_revision": rev}))
    assert saved["reveal"]["override"] == "B"
    assert 'name="override_seen" value="B"' in w.client.get(browser).text
    cleared = ok(w.put(action, {"seen": "B", "answer": "", "question_revision": rev}))
    assert cleared["reveal"]["override"] is None
    stale = {"seen": "B", "answer": "A", "question_revision": rev}
    assert w.put(action, stale).status_code == 409
    assert (
        w.client.post(
            browser + "/override",
            data={"override_seen": "B", "answer": "A", "question_revision": rev},
            headers={"origin": HOME},
        ).status_code
        == 409
    )
    assert w.stored()["overrides"][0]["answer"] is None


@pytest.mark.parametrize("missing", ["kind", "resolved", "duplicate-letter"])
def test_ungradable_upload_never_replaces_an_exam_question(w, missing):
    exam_with_answer(w)
    bank = deepcopy(BANK)
    q = bank["questions"][0]
    if missing == "duplicate-letter":
        q["choices"][1]["letter"] = "A"
    else:
        del q[missing]
    assert upload(w, bank).status_code == 400
    w.now += timedelta(hours=2)
    ok(upload(w, BANK))
    assert w.session()["results"]["right"] == 1


def test_a_checked_interactive_answer_survives_a_replacement_waiting_for_review(w):
    path = f"/exams/{CODE}/review/enb-5"
    rev = ok(w.get(path))["seen"]
    ok(w.post(path, {"action": "accept", "seen": rev, "items": [0]}))
    s = ok(w.move(w.start(), "go", to=4))
    checked = ok(w.move(s, "pick", qid="enb-5", item=[0, 0]))
    assert checked["question"]["outcome"]["ok"]
    bank = deepcopy(BANK)
    q = bank["questions"][4]
    q["number"] = 12
    q["resolved"]["items"] = ["Network"]
    ok(upload(w, bank))
    assert ok(w.get(path))["seen"] != rev
    q["stemHtml"] = "Another task entirely"
    ok(upload(w, bank))
    session = w.session()
    assert session["question"]["number"] == 5 and session["total"] == 5
    result = ok(w.move(session, "finish"))["results"]
    assert result["right"] == 1 and result["total"] == 5
    assert result["rows"][-1]["number"] == 5
    assert result["rows"][-1]["can_open"] is False
    assert f"/x/{CODE}/q/enb-5" not in w.client.get(f"/x/{CODE}/play").text


def test_change_to_pass_mark_preserves_history_and_live_question_links(w):
    done = ok(w.move(exam_with_answer(w), "finish"))
    bank = deepcopy(BANK)
    bank["exam"]["settings"]["passPct"] = 20
    bank["questions"][0]["votes"][0]["votes"] += 1
    ok(upload(w, bank))
    score = w.session()["results"]
    assert score == done["results"] and not score["passed"]
    assert f"/x/{CODE}/q/enb-1" in w.client.get(f"/x/{CODE}/play").text
    history = ok(w.move(w.session(), "done"))["history"]
    assert not history[0]["passed"]
    # An older client can still edit when a vote count was the only change.
    edited = ok(
        w.put(f"/exams/{CODE}/questions/enb-1/override", {"seen": None, "answer": "B"})
    )
    assert edited["reveal"]["override"] == "B"
