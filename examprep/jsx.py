"""The few JavaScript behaviours the ported rules depend on, so results match the TypeScript.

JavaScript sorts and compares strings by UTF-16 code unit, not code point; ``trim`` and ``\\s``
use their own whitespace set; ``new Date(iso)`` reads a time with no offset as local time.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

# What JavaScript's \s and String.trim treat as white space (not Python's: \x1c-\x1f, \x85).
WS = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"

# The zone a time with no offset is read in; the app's default EXAMPREP_TZ.
LOCAL = ZoneInfo("Europe/London")

_ISO = re.compile(
    r"^([+-]\d{6}|\d{4})-(\d\d)-(\d\d)"
    r"(?:[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?(Z|z|[+-]\d\d:?\d\d)?)?$"
)


def u16(s: str) -> bytes:
    """Sort key giving JavaScript's UTF-16 code-unit order."""
    return s.encode("utf-16-be", "surrogatepass")


def sort_chars(chars: Iterable[str]) -> list[str]:
    """``[...chars].sort()``."""
    return sorted(chars, key=u16)


def js_trim(s: str) -> str:
    """``String.prototype.trim``."""
    return re.sub(f"^[{WS}]+|[{WS}]+$", "", s)


def _offset(zone: str) -> timezone:
    digits = zone[1:].replace(":", "")
    delta = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return timezone(-delta if zone[0] == "-" else delta)


def parse_date_ms(s: str) -> float | None:
    """``Date.parse`` for the ISO shapes the app writes; ``None`` where JavaScript gives NaN."""
    m = _ISO.match(s)
    if not m:
        return None
    y, mo, d, h, mi, sec, frac, zone = m.groups()
    hour, minute, second = int(h or 0), int(mi or 0), int(sec or 0)
    if (
        not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31)
        or minute > 59
        or second > 59
        or hour > 24
    ):
        return None
    if hour == 24 and (minute or second or int(frac or 0)):
        return None
    try:
        # V8 lets the day run past the month's end (30 February is 2 March) and allows 24:00.
        naive = datetime(int(y), int(mo), 1) + timedelta(
            days=int(d) - 1, hours=hour, minutes=minute, seconds=second
        )
    except (ValueError, OverflowError):
        return None
    if zone in ("Z", "z") or (zone is None and h is None):  # date-only forms are UTC
        aware = naive.replace(tzinfo=UTC)
    elif zone:
        aware = naive.replace(tzinfo=_offset(zone))
    else:
        aware = naive.replace(tzinfo=LOCAL)
    return aware.timestamp() * 1000 + int((frac or "0")[:3].ljust(3, "0"))


# ICU root order of the ASCII punctuation and symbols (all before digits).
_PUNCT = "_-,;:!?.'\"()[]{}@*/\\&#%`^+<=>|~$"


def locale_key(s: str):
    """A collation key close to ICU's root order, as ``localeCompare`` uses.

    shortcut: covers Latin text, digits, punctuation, accents and case; other scripts fall back
    to code point order, upgrade to PyICU if a bank ever carries them.
    """
    nfd = unicodedata.normalize("NFD", s)
    base = [c for c in nfd.replace("ß", "ss") if not unicodedata.combining(c)]

    def cls(c: str) -> tuple:
        if c.isspace():
            return (0, 0)
        if c in _PUNCT:
            return (1, _PUNCT.index(c))
        cat = unicodedata.category(c)
        if cat[0] == "P":
            return (2, ord(c))
        if cat[0] == "S":
            return (3, ord(c))
        if cat[0] == "N":
            return (4, ord(c))
        return (5, ord(c.lower()))

    primary = [cls(c) for c in base]
    accents = [
        tuple(ord(k) for k in unicodedata.normalize("NFD", c)[1:])
        for c in _clusters(nfd.replace("ß", "ss"))
    ]
    case = [c.isupper() for c in base]  # lower before upper
    return primary, accents, case, s.count("ß")


def _clusters(nfd: str) -> list[str]:
    out: list[str] = []
    for c in nfd:
        if unicodedata.combining(c) and out:
            out[-1] += c
        else:
            out.append(c)
    return out


def locale_sorted(items: list, key) -> list:
    """Stable ``sort((a, b) => a.localeCompare(b))``."""
    return sorted(items, key=lambda x: locale_key(key(x)))


def js_round(x: float) -> int:
    """``Math.round``: halves go up (``-2.5`` gives ``-2``)."""
    f = math.floor(x)
    return f + 1 if x - f >= 0.5 else f


def js_num(x: float) -> str:
    """``String(x)`` for a number: shortest round-trip digits in JavaScript's layout."""
    if math.isnan(x):
        return "NaN"
    if x in (math.inf, -math.inf):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    sign, digits, exp = Decimal(repr(float(x))).as_tuple()
    ds = "".join(map(str, digits)).rstrip("0") or "0"
    n = len(digits) + int(exp)  # value is 0.<digits> x 10^n
    k = len(ds)
    if k <= n <= 21:
        body = ds + "0" * (n - k)
    elif 0 < n <= 21:
        body = ds[:n] + "." + ds[n:]
    elif -6 < n <= 0:
        body = "0." + "0" * -n + ds
    else:
        e = n - 1
        tail = f"e{'+' if e >= 0 else '-'}{abs(e)}"
        body = ds[0] + ("." + ds[1:] if k > 1 else "") + tail
    return ("-" if sign else "") + body


def iso_ms(ms: float) -> str:
    """``new Date(ms).toISOString()``."""
    ms = int(ms)
    d = datetime(1970, 1, 1) + timedelta(milliseconds=ms)
    return f"{d:%Y-%m-%dT%H:%M:%S}.{ms % 1000:03d}Z"
