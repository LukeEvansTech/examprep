# pylint: disable=missing-function-docstring
"""The Python rules give the same results as the TypeScript on every case in ``oracle.json``.

The file is written by ``tests/py/gen-oracle.mjs``, which runs the real TypeScript functions.
It holds inputs where JavaScript and Python differ: UTF-16 against code point order, emoji and
lone surrogates, ``\\s`` and ``trim`` white space, ``localeCompare``, falsy ``[]``/``{}``, ISO
dates read in local time across a daylight-saving change, and a half-open float count.

The checked-in file is a deterministic sample (under 1 MB): every hand-picked case plus a seeded
random subset of each area. To regenerate the sample or the whole battery (about 8 MB), run from
a worktree with the TypeScript dependencies installed::

    TZ=Europe/London LC_ALL=en_US.UTF-8 node tests/py/gen-oracle.mjs          # the sample
    TZ=Europe/London LC_ALL=en_US.UTF-8 node tests/py/gen-oracle.mjs --full   # everything

then run this module against it. Do not check the full file in.
"""

import json
import random
from datetime import datetime
from pathlib import Path

import pytest
from examprep import jsx, md, resolve, rules

ORACLE = json.loads(
    (Path(__file__).parent / "oracle.json").read_text(encoding="utf-8")
)["cases"]


def _cases(area):
    return [
        pytest.param(c["in"], c["out"], id=f"{area}-{i}")
        for i, c in enumerate(ORACLE[area])
    ]


@pytest.mark.parametrize("given,want", _cases("resolve"))
def test_resolve(given, want):
    assert resolve.resolve(given["q"], given["e"]) == want


@pytest.mark.parametrize("given,want", _cases("grading"))
def test_grading(given, want):
    fn = given["fn"]
    if fn == "isCorrect":
        got = rules.is_correct(given["q"], given["s"], given["given"])
    elif fn == "effectiveAnswer":
        got = rules.effective_answer(given["q"], given["s"])
    elif fn == "normalise":
        got = rules.normalise(given["given"], given["q"])
    elif fn == "playable":
        got = [
            rules.playable(given["q"], given["s"]),
            rules.needs_review(given["q"], given["s"]),
        ]
    else:
        got = rules.toggle_pick(given["q"], given["given"], given["letter"])
    assert got == want


@pytest.mark.parametrize("given,want", _cases("stats"))
def test_stats(given, want):
    qs, s = given["qs"], given["s"]
    assert rules.stats(qs, s) == want["stats"]
    assert rules.topic_stats(qs, s) == want["topics"]
    assert [[k, a["id"]] for k, a in rules.last_answers(s).items()] == want["last"]


@pytest.mark.parametrize("given,want", _cases("pick"))
def test_pick(given, want):
    got = [
        q["id"]
        for q in rules.pick_questions(
            given["qs"], given["s"], given["p"], rng=random.Random(1)
        )
    ]
    ids = want["ids"]
    if given["p"].get("count") and given["p"]["mode"] == "srs":
        assert len(got) == len(ids)  # a slice of a shuffle: only its length is fixed
    elif given["p"]["mode"] == "srs":
        k = want[
            "dueCount"
        ]  # due questions come first, in shuffled order; the rest is ordered
        assert sorted(got[:k]) == sorted(ids[:k]) and got[k:] == ids[k:]
    elif given["p"].get("order") == "number":
        assert got == ids
    else:
        assert len(got) == len(ids)
        if not given["p"].get("count"):
            assert sorted(got) == sorted(ids)


@pytest.mark.parametrize("given,want", _cases("topics"))
def test_topic_order(given, want):
    assert [t["topic"] for t in rules.topic_stats(given["qs"], given["s"])] == want


@pytest.mark.parametrize("given,want", _cases("due"))
def test_due(given, want):
    now = datetime.fromisoformat(given["now"])
    assert sorted(rules.due_ids(given["s"], now)) == want


@pytest.mark.parametrize("given,want", _cases("reconcile"))
def test_reconcile(given, want):
    got = rules.reconcile(given["s"], given["bank"])
    assert got == want["r"] and (got is given["s"]) == want["same"]


@pytest.mark.parametrize("given,want", _cases("md"))
def test_md(given, want):
    assert md.md(given["src"]) == want


@pytest.mark.parametrize("given,want", _cases("dates"))
def test_dates(given, want):
    assert jsx.parse_date_ms(given["s"]) == want
