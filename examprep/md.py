"""Just enough Markdown for the explanations: paragraphs, lists, code, bold, em, links.

Port of ``web/src/md.ts``. The whitespace classes are JavaScript's, not Python's.
"""

from __future__ import annotations

import re

from examprep.jsx import WS, js_trim

_ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}
_BULLET = re.compile(rf"^[{WS}]*[-*•][{WS}]+")
_NUMBER = re.compile(rf"^[{WS}]*[0-9]+[.)][{WS}]+")


def _esc(s: str) -> str:
    return re.sub(r'[&<>"]', lambda m: _ESC[m.group()], s)


def _inline(s: str) -> str:
    s = _esc(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(rf"(^|[^*])\*([^*{WS}][^*]*)\*", r"\1<em>\2</em>", s)
    return re.sub(
        r"\[([^\]]+)\]\((https?://[^)" + WS + r"]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        s,
    )


def md(src: str) -> str:
    """Render Markdown to the small HTML subset."""
    out = []
    for block in re.split(r"\n{2,}", js_trim(src)):
        lines = block.split("\n")
        if all(_BULLET.match(x) for x in lines):
            out.append(
                "<ul>"
                + "".join(f"<li>{_inline(_BULLET.sub('', x, 1))}</li>" for x in lines)
                + "</ul>"
            )
        elif all(_NUMBER.match(x) for x in lines):
            out.append(
                "<ol>"
                + "".join(f"<li>{_inline(_NUMBER.sub('', x, 1))}</li>" for x in lines)
                + "</ol>"
            )
        else:
            out.append("<p>" + "<br>".join(_inline(x) for x in lines) + "</p>")
    return "".join(out)
