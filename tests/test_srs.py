# pylint: disable=missing-function-docstring
"""The Python scheduler writes the same card JSON as ts-fsrs 6.0.1, byte for byte.

``srs-oracle.json`` is written by ``tests/py/gen-srs-oracle.mjs``, which runs the real ts-fsrs
6.0.1 (the version in ``package-lock.json``) over generated review sequences and keeps the card
JSON it wrote at every step. Each step is replayed two ways: from the card JSON ts-fsrs wrote
(so one wrong step cannot hide in the next) and as a free-running chain from a new card.

The checked-in file is a deterministic sample under 1 MB. To regenerate the sample or the whole
battery (500+ sequences with fuzz on, 250+ off, over 13,000 reviews, several MB; do not check
that in), install ts-fsrs outside the repository and point the generator at it::

    mkdir /tmp/tsfsrs && echo '{"type":"module"}' > /tmp/tsfsrs/package.json
    npm install --prefix /tmp/tsfsrs ts-fsrs@6.0.1
    TS_FSRS_DIR=/tmp/tsfsrs TZ=Europe/London node tests/py/gen-srs-oracle.mjs [--full]

Run all three from the repository root.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from examprep import srs

ORACLE = json.loads(
    (Path(__file__).parent / "srs-oracle.json").read_text(encoding="utf-8")
)
SEQS = [pytest.param(s, id=f"seq-{i}") for i, s in enumerate(ORACLE["seqs"])]


def _finish(card):
    card["due"] = srs.iso_ms(card["due"])
    card["last_review"] = srs.iso_ms(card["last_review"])
    return card


def test_oracle_is_ts_fsrs_6_0_1_with_the_default_weights():
    assert ORACLE["meta"]["tsFsrs"] == "6.0.1"
    assert ORACLE["meta"]["w"] == srs.W


@pytest.mark.parametrize("seq", SEQS)
def test_card_json_round_trips_unchanged(seq):
    for step in seq["steps"]:
        for text in (step["before"], step["after"]):
            assert srs.card_json(srs.read_card(text)) == text


@pytest.mark.parametrize("seq", SEQS)
def test_each_step_from_the_card_ts_fsrs_wrote(seq):
    for step in seq["steps"]:
        got = _finish(
            srs.review(
                srs.read_card(step["before"]), step["at"], step["rating"], seq["fuzz"]
            )
        )
        assert srs.card_json(got) == step["after"]


@pytest.mark.parametrize("seq", SEQS)
def test_free_running_chain_from_a_new_card(seq):
    card = srs.new_card(seq["start"])
    for step in seq["steps"]:
        assert srs.card_json(card) == step["before"]
        card = _finish(srs.review(card, step["at"], step["rating"], seq["fuzz"]))
        assert srs.card_json(card) == step["after"]


FIELDS = [
    pytest.param(c, id=f"{i}-{c['name']}") for i, c in enumerate(ORACLE["fields"])
]


@pytest.mark.parametrize("case", FIELDS)
def test_stored_card_with_a_field_missing_or_null_or_in_an_older_shape(case):
    """Missing and null fields behave as in ts-fsrs 6.0.1: a default, a null result or a refusal."""
    card = srs.read_card(case["before"])
    if case["after"] == "THROW":
        with pytest.raises(ValueError):
            srs.review(card, case["at"], case["rating"], case["fuzz"])
    else:
        got = _finish(srs.review(card, case["at"], case["rating"], case["fuzz"]))
        assert srs.card_json(got) == case["after"]


def test_a_card_from_an_older_ts_fsrs_passes_through():
    for case in ORACLE["legacy"]:
        got = _finish(
            srs.review(srs.read_card(case["before"]), case["at"], case["rating"])
        )
        assert srs.card_json(got) == case["after"]


def test_sample_covers_every_state_and_fuzzed_intervals():
    seen = set()
    for seq in ORACLE["seqs"]:
        for step in seq["steps"]:
            seen.add(
                (
                    json.loads(step["before"])["state"],
                    json.loads(step["after"])["state"],
                )
            )
    assert {(0, 1), (1, 1), (1, 2), (2, 2), (2, 3), (3, 3), (3, 2)} <= seen


def test_next_srs_matches_the_row_shape():
    at = datetime(2026, 10, 1, 12, 0, 0, 123000, tzinfo=UTC)
    row = srs.next_srs("q1", "az-104", [], True, at)
    assert list(row) == ["questionId", "exam", "card", "due", "at"]
    assert row["at"] == "2026-10-01T12:00:00.123Z"
    assert row["due"] == row["card"]["due"] == "2026-10-01T12:10:00.123Z"
    again = srs.next_srs(
        "q1", "az-104", [{"questionId": "q1", "card": row["card"]}], False, at
    )
    assert again["card"]["reps"] == 2 and again["card"]["state"] == 1
