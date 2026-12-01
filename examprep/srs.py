"""Spaced-repetition scheduling: a port of what the app's ``nextSrs`` runs in ts-fsrs 6.0.1.

``nextSrs`` calls ``fsrs(generatorParameters({enable_fuzz: true})).next(card, at, Good|Again)``
on the legacy API. That is the FSRS-6 model with the default weights, request retention 0.9,
maximum interval 36500, learning steps 1m 10m, relearning step 10m and short-term scheduling on.
Only that configuration is ported. Cards are dicts shaped like the JSON ts-fsrs writes; dates
inside are ISO strings. ``card_json`` prints one exactly as ``JSON.stringify`` does.

Reproduced from JavaScript: ``Math.round``, number-to-string for the fuzz seed and the JSON,
``Math.imul``, ``Date`` as whole milliseconds, spread order of the card's keys.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

from examprep.jsx import iso_ms, js_num, js_round, parse_date_ms

NEW, LEARNING, REVIEW, RELEARNING = 0, 1, 2, 3
AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4

W = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666,
    0.796, 1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658,
    0.1542,
]  # fmt: skip
S_MIN, S_MAX, D_MIN, D_MAX = 0.001, 36500, 1, 10
RETENTION = 0.9
MAX_INTERVAL = 36500
LEARNING_STEPS = (1.0, 10.0)  # minutes
RELEARNING_STEPS = (10.0,)
MS_DAY = 86400000

_UNDEF = object()  # a key whose value is undefined: kept in place, left out of the JSON


NAN = math.nan


def _min(*xs: float) -> float:
    """``Math.min``: NaN wins."""
    return NAN if any(math.isnan(x) for x in xs) else min(xs)


def _max(*xs: float) -> float:
    """``Math.max``: NaN wins."""
    return NAN if any(math.isnan(x) for x in xs) else max(xs)


def _div(a: float, b: float) -> float:
    """``a / b`` where dividing by zero gives infinity or NaN, not an error."""
    if b == 0:
        return (
            NAN
            if a == 0 or math.isnan(a)
            else math.copysign(math.inf, a) * math.copysign(1, b)
        )
    return a / b


def _floor(x: float) -> float:
    return x if not math.isfinite(x) else math.floor(x)


def _ms(x: float) -> float:
    """``new Date(x).getTime()``: whole milliseconds, NaN for an invalid date."""
    return x if not math.isfinite(x) else int(x)


def _num(card: dict[str, Any], key: str) -> float:
    """A card field read in arithmetic: missing is NaN (undefined), null is 0."""
    if key not in card:
        return NAN
    return 0.0 if card[key] is None else card[key]


def _clamp(x: float, lo: float, hi: float) -> float:
    return _min(_max(x, lo), hi)


def _round_to(x: float, decimals: int = 8) -> float:
    factor = 10.0**decimals
    return js_round(x * factor) / factor


_DECAY = -W[20]
_FACTOR = _round_to(math.exp((1 / _DECAY) * math.log(0.9)) - 1)


def _forgetting_curve(t: float, s: float) -> float:
    return _round_to(math.pow(1 + _div(_FACTOR * t, s), _DECAY))


def _init_difficulty(g: int) -> float:
    return _round_to(W[4] - math.exp((g - 1) * W[5]) + 1)


def _next_difficulty(d: float, g: int) -> float:
    delta = -W[6] * (g - 3)
    nxt = d + _round_to(delta * (10 - d) / 9)
    reverted = _round_to(W[7] * _init_difficulty(EASY) + (1 - W[7]) * nxt)
    return _clamp(reverted, 1, 10)


def _recall_stability(d: float, s: float, r: float, g: int) -> float:
    hard = W[15] if g == HARD else 1
    easy = W[16] if g == EASY else 1
    grown = s * (
        1
        + math.exp(W[8]) * (11 - d) * math.pow(s, -W[9])
        * (math.exp((1 - r) * W[10]) - 1) * hard * easy
    )  # fmt: skip
    return _round_to(_clamp(grown, S_MIN, S_MAX))


def _forget_stability(d: float, s: float, r: float) -> float:
    lapsed = (
        W[11]
        * math.pow(d, -W[12])
        * (math.pow(s + 1, W[13]) - 1)
        * math.exp((1 - r) * W[14])
    )
    return _round_to(_clamp(lapsed, S_MIN, S_MAX))


def _short_term_stability(s: float, g: int) -> float:
    sinc = math.pow(s, -W[19]) * math.exp(W[17] * (g - 3 + W[18]))
    return _round_to(_clamp(s * (_max(sinc, 1) if g >= HARD else sinc), S_MIN, S_MAX))


def _step(
    mem: tuple[float, float, bool], t: int, g: int, r: float | None
) -> tuple[float, float]:
    """The new (difficulty, stability) of the model's ``next_state``."""
    d, s, fresh = mem
    if t < 0:
        raise ValueError(f"Invalid delta_t {t}")
    if fresh:  # difficulty === 0 && stability === 0 (null is not 0 here)
        return _clamp(_init_difficulty(g), 1, 10), _clamp(W[g - 1], S_MIN, S_MAX)
    if d < 1 or s < S_MIN:
        raise ValueError("Invalid memory state")
    r = _forgetting_curve(t, s) if r is None else r
    if t == 0:
        new_s = _short_term_stability(s, g)
    elif g == AGAIN:
        floor = _round_to(s / math.exp(W[17] * W[18]))
        new_s = _clamp(floor, S_MIN, _forget_stability(d, s, r))
    else:
        new_s = _recall_stability(d, s, r, g)
    return _next_difficulty(d, g), new_s


def _next_interval(s: float) -> float:
    return _max(js_round(s / _FACTOR * (math.pow(RETENTION, 1 / _DECAY) - 1)), 1)


def _fnv1a32(text: str) -> int:
    h = 2166136261
    for ch in text:
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return h


def _rng(seed: str) -> float:
    """The first value of ``mulberry32(fnv1a32(seed))``."""
    t = (_fnv1a32(seed) + 1831565813) & 0xFFFFFFFF
    t = _imul(t ^ (t >> 15), t | 1)
    t = (t ^ (t + _imul(t ^ (t >> 7), t | 61))) & 0xFFFFFFFF
    return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296


def _imul(a: int, b: int) -> int:
    return (a * b) & 0xFFFFFFFF


def _fuzz_range(interval: float, elapsed: int) -> tuple[float, float]:
    delta = 1.0
    for start, end, factor in ((2.5, 7, 0.15), (7, 20, 0.1), (20, math.inf, 0.05)):
        delta += factor * _max(_min(interval, end) - start, 0)
    capped = _min(interval, MAX_INTERVAL)
    low = _max(2, js_round(capped - delta))
    high = _min(js_round(capped + delta), MAX_INTERVAL)
    if capped > elapsed:
        low = _max(low, elapsed + 1)
    return _min(low, high), high


def _interval(s: float, elapsed: int, seed: str, fuzz: bool) -> float:
    """``scheduler_next_interval``."""
    base = _next_interval(s)
    if not fuzz or base < 2.5:
        return js_round(base)
    low, high = _fuzz_range(base, elapsed)
    return _floor(_rng(seed) * (high - low + 1) + low)


def _learning_steps(state: int, step: int) -> dict[int, tuple[float, int]]:
    steps = RELEARNING_STEPS if state in (RELEARNING, REVIEW) else LEARNING_STEPS
    if not steps or step >= len(steps):
        return {}
    if state == REVIEW:
        return {AGAIN: (steps[max(0, step)], 0)}
    first = steps[0]
    second = steps[1] if len(steps) > 1 else None
    hard = first * 1.5 if second is None else (first + second) / 2
    out = {AGAIN: (first, 0), HARD: (hard, step)}
    if step + 1 < len(steps):
        nxt = second if step == 0 and second is not None else steps[step + 1]
        if nxt > 0:
            out[GOOD] = (nxt, step + 1)
    return out


def _parse(v: Any) -> float:
    ms = v if isinstance(v, (int, float)) else parse_date_ms(str(v))
    if ms is None:
        raise ValueError(f"Invalid date:[{v}]")
    return ms


def _apply_steps(
    nxt: dict[str, Any],
    cur: dict[str, Any],
    when: tuple[int, int, str, bool],
    grade: int,
    to_state: int,
) -> None:
    now, elapsed, seed, fuzz = when
    cur["learning_steps"] = cur.get("learning_steps") or 0
    minutes, next_step = _learning_steps(cur["state"], cur["learning_steps"]).get(
        grade, (0, 0)
    )
    minutes = js_round(max(0, minutes) * 60) / 60
    next_step = max(0, next_step)
    if 0 < minutes < 1440:
        nxt["learning_steps"] = next_step
        nxt["scheduled_days"] = 0
        nxt["state"] = to_state
        nxt["due"] = _ms(now + minutes * 60 * 1000)
    else:
        nxt["state"] = REVIEW
        if minutes >= 1440:
            nxt["learning_steps"] = next_step
            nxt["due"] = _ms(now + minutes * 60 * 1000)
            nxt["scheduled_days"] = math.floor(minutes / 1440)
        else:
            nxt["learning_steps"] = 0
            days = _interval(nxt["stability"], elapsed, seed, fuzz)
            nxt["scheduled_days"] = days
            nxt["due"] = _ms(now + days * 24 * 60 * 60 * 1000)


_STATE_NAMES = {
    "New": NEW,
    "Learning": LEARNING,
    "Review": REVIEW,
    "Relearning": RELEARNING,
}


def _state(v: Any) -> int:
    """``TypeConvert.state`` plus the scheduler's refusal of anything it cannot switch on."""
    if isinstance(v, str):
        v = _STATE_NAMES.get(v[:1].upper() + v[1:].lower())
    if isinstance(v, bool) or v not in (NEW, LEARNING, REVIEW, RELEARNING):
        raise ValueError("Invalid state")
    return int(v)


def _convert(card: dict[str, Any]) -> dict[str, Any]:
    """``TypeConvert.card``: a spread copy, so the key order of the input is kept."""
    out = dict(card)
    out["state"] = _state(card.get("state"))
    out["due"] = _parse(card.get("due"))
    last = card.get("last_review")
    out["last_review"] = _parse(last) if last and last is not _UNDEF else _UNDEF
    return out


# pylint: disable-next=too-many-locals  # one pass mirrors the library
def review(
    card: dict[str, Any], at_ms: float, grade: int, fuzz: bool = True
) -> dict[str, Any]:
    """``fsrs(...).next(card, at, grade).card`` with Date fields as epoch milliseconds.

    ``fuzz`` is the ``enable_fuzz`` option; the app sets it.
    """
    if grade not in (AGAIN, HARD, GOOD, EASY):
        raise ValueError(f"Invalid grade {grade}")
    at = int(at_ms)
    cur = _convert(card)
    last_state = cur["state"]
    elapsed = 0
    if last_state != NEW and cur["last_review"] is not _UNDEF:
        elapsed = int(at // MS_DAY - int(cur["last_review"]) // MS_DAY)
    cur["last_review"] = at
    cur["reps"] = _num(cur, "reps") + 1
    d0, s0 = _num(cur, "difficulty"), _num(cur, "stability")
    fresh = all(
        isinstance(cur.get(k), (int, float)) and cur[k] == 0
        for k in ("difficulty", "stability")
    )
    seed = f"{at}_{js_num(cur['reps'])}_{js_num(d0 * s0)}"

    when = (at, elapsed, seed, fuzz)

    def ds(t: int, g: int, r: float | None = None) -> dict[str, Any]:
        d, s = _step((d0, s0, fresh), t, g, r)
        out = dict(cur)
        out["difficulty"], out["stability"] = d, s
        return out

    if last_state != REVIEW:
        nxt = ds(elapsed, grade)
        _apply_steps(
            nxt, cur, when, grade, LEARNING if last_state == NEW else last_state
        )
        return nxt
    r = _forgetting_curve(elapsed, s0)
    again, hard, good, easy = (ds(elapsed, g, r) for g in (AGAIN, HARD, GOOD, EASY))
    raw = [_interval(c["stability"], elapsed, seed, fuzz) for c in (hard, good, easy)]
    first = _min(raw[0], MAX_INTERVAL)
    second = _min(_max(raw[1], 0 if first == 0 else first + 1), MAX_INTERVAL)
    third = _min(_max(raw[2], 0 if second == 0 else second + 1), MAX_INTERVAL)
    for c, days in ((hard, first), (good, second), (easy, third)):
        c["scheduled_days"] = days
        c["due"] = _ms(at + days * 24 * 60 * 60 * 1000)
        c["state"] = REVIEW
        c["learning_steps"] = 0
    _apply_steps(again, cur, when, AGAIN, RELEARNING)
    again["lapses"] = _num(again, "lapses") + 1
    return {AGAIN: again, HARD: hard, GOOD: good, EASY: easy}[grade]


def new_card(at_ms: float) -> dict[str, Any]:
    """``createEmptyCard(at)`` as JSON-shaped data."""
    return {
        "due": iso_ms(at_ms),
        "stability": 0,
        "difficulty": 0,
        "scheduled_days": 0,
        "reps": 0,
        "lapses": 0,
        "learning_steps": 0,
        "state": NEW,
        "last_review": _UNDEF,
    }


def next_card(
    card: dict[str, Any] | None, at: datetime | float, correct: bool
) -> dict[str, Any]:
    """The card after a graded answer: Good if correct, else Again (dates as ISO strings)."""
    at_ms = at.timestamp() * 1000 if isinstance(at, datetime) else at
    at_ms = math.floor(at_ms)
    out = review(
        card if card is not None else new_card(at_ms), at_ms, GOOD if correct else AGAIN
    )
    out["due"] = iso_ms(out["due"])
    out["last_review"] = iso_ms(out["last_review"])
    return out


def next_srs(
    qid: str, exam: str, srs_rows: list[dict[str, Any]], correct: bool, at: datetime
) -> dict[str, Any]:
    """The ``SrsRow`` ``nextSrs`` returns (``card`` still a dict)."""
    prev = next((r["card"] for r in srs_rows if r["questionId"] == qid), None)
    card = next_card(prev, at, correct)
    return {
        "questionId": qid,
        "exam": exam,
        "card": card,
        "due": card["due"],
        "at": iso_ms(math.floor(at.timestamp() * 1000)),
    }


def _js_json(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        return js_num(v) if math.isfinite(v) else "null"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ",".join("null" if x is _UNDEF else _js_json(x) for x in v) + "]"
    return (
        "{"
        + ",".join(
            f"{json.dumps(k)}:{_js_json(x)}" for k, x in v.items() if x is not _UNDEF
        )
        + "}"
    )


def card_json(card: dict[str, Any]) -> str:
    """``JSON.stringify(card)``."""
    return _js_json(card)


def read_card(text: str) -> dict[str, Any]:
    """A card from its stored JSON, unchanged (a null ``last_review`` stays null)."""
    return json.loads(text)
