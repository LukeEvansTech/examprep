"""Bank HTML reduced to formatting tags, rebuilt from scratch.

Port of ``web/src/sanitize.ts``. The output is built here, never copied: every text run is
escaped, every attribute is dropped except the few set below, images only point at our own
``/img`` store, and links only go to ``http(s)``. A browser's DOM parser repairs broken markup in
ways this does not: unclosed tags are closed at the end, and a stray ``<td>`` is kept as a tag.
"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser

from . import words

TAGS = set(
    "p br b strong i em u code pre ul ol li span div sub sup table thead tbody tr td th"
    " img a blockquote h4 h5".split()
)
DROP = {"script", "style", "iframe", "object", "embed", "template", "noscript"}
VOID = {"br", "img"}
IMAGE = re.compile(r"^[\w.-]+\.(png|jpe?g|gif|webp)$", re.IGNORECASE)


def _visible(text: str) -> bool:
    """Spaces and invisible formatting characters do not describe a diagram."""
    return any(c.isprintable() and not c.isspace() for c in text)


class _Clean(HTMLParser):
    def __init__(self, exam: str) -> None:
        super().__init__(convert_charrefs=True)
        self.exam = exam
        self.has_words = False
        self.out: list[str] = []
        self.open: list[str] = []  # allowed tags still open
        self.drop: list[str] = []  # dropped tags still open: nothing inside is kept

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.drop or tag in DROP:
            if tag in DROP and tag != "embed":  # embed has no end tag
                self.drop.append(tag)
            return
        if tag not in TAGS:
            return  # unwrapped: its content stays
        have = {k: v or "" for k, v in attrs}
        if tag == "img":
            name = have.get("src", "").split("/")[-1]
            if not IMAGE.match(name):
                return
            url = escape(f"/img/{self.exam}/{name}")
            alt = ""
            if "alt" in have:
                description = have["alt"].strip()
                if _visible(description):
                    self.has_words = True
                    alt = f' alt="{escape(description)}"'
                else:
                    alt = ' alt=""'
            img = f'<img src="{url}"{alt} loading="lazy">'
            if self.open and self.open[-1] == "a":
                self.out.append(img)
            else:
                self.out.append(f'<a href="{url}" target="_blank">{img}</a>')
            return
        if tag == "a" and re.match(r"^https?://", have.get("href", "")):
            href = escape(have["href"])
            self.out.append(f'<a href="{href}" target="_blank" rel="noopener">')
        else:
            self.out.append(f"<{tag}>")
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)  # HTML ignores the slash on a non-void tag

    def handle_endtag(self, tag: str) -> None:
        if self.drop:
            if tag == self.drop[-1]:
                self.drop.pop()
            return
        if tag in self.open:
            while self.open:
                done = self.open.pop()
                self.out.append(f"</{done}>")
                if done == tag:
                    break

    def handle_data(self, data: str) -> None:
        if not self.drop:
            if _visible(data):
                self.has_words = True
            self.out.append(escape(data))


def sanitize(html: str, exam: str, *, choice: bool = False) -> str:
    """The safe form of a question or choice's HTML for exam ``exam``."""
    p = _Clean(exam)
    p.feed(html)
    p.close()
    while p.open:
        p.out.append(f"</{p.open.pop()}>")
    output = "".join(p.out)
    # A decorative image beside text stays silent. Alone it cannot leave an answer with just a letter.
    if choice and not p.has_words:
        fallback = f' alt="{escape(words.UNDESCRIBED_IMAGE)}" loading="lazy">'
        return re.sub(
            r'(?: alt="")? loading="lazy">', lambda _: fallback, output, count=1
        )
    return output
