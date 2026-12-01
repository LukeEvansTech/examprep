# pylint: disable=missing-function-docstring,line-too-long
"""Port of ``web/src/sanitize.ts``: formatting tags stay, everything else is rebuilt or dropped."""

import pytest
from examprep.sanitize import sanitize

IMG = '<a href="/img/ex/shot.png" target="_blank"><img src="/img/ex/shot.png" loading="lazy"></a>'

CASES = [
    ("<p>Hi <b>there</b></p>", "<p>Hi <b>there</b></p>"),
    ("a<br>b", "a<br>b"),
    ("<p onclick='x()' style='color:red'>t</p>", "<p>t</p>"),
    ("x<script>alert(1)</script>y", "xy"),
    ("<style>p{}</style>t", "t"),
    ("<iframe src=//e><p>in</p></iframe>after", "after"),
    ("a<embed src=x>b", "ab"),
    ("<font color=red>x</font>", "x"),
    ("<span><u>x</span>", "<span><u>x</u></span>"),
    ("a &lt;script&gt; b &amp; c", "a &lt;script&gt; b &amp; c"),
    ("1 < 2 > 0", "1 &lt; 2 &gt; 0"),
    ("<!-- note -->t", "t"),
    ('<img src="https://h/p/shot.png" onerror="x()">', IMG),
    ('<img src="shot.png">', IMG),
    ('<img src="a/shot.svg">', ""),
    ('<img src="">', ""),
    ("<img>", ""),
    (
        '<a href="https://h/x"><img src="shot.png"></a>',
        '<a href="https://h/x" target="_blank" rel="noopener"><img src="/img/ex/shot.png" loading="lazy"></a>',
    ),
    ('<a href="javascript:alert(1)">x</a>', "<a>x</a>"),
    ('<a href="data:text/html,x">x</a>', "<a>x</a>"),
    (
        '<a href="https://h/?a=1&b=2" onclick="x">x</a>',
        '<a href="https://h/?a=1&amp;b=2" target="_blank" rel="noopener">x</a>',
    ),
    (
        "<a href='https://h/\"><script>'>x</a>",
        '<a href="https://h/&quot;&gt;&lt;script&gt;" target="_blank" rel="noopener">x</a>',
    ),
    ("<b>unclosed", "<b>unclosed</b>"),
    ("</p>stray", "stray"),
    ("<table><tr><td>c</td></tr></table>", "<table><tr><td>c</td></tr></table>"),
]


@pytest.mark.parametrize("src,want", CASES)
def test_sanitize(src, want):
    assert sanitize(src, "ex") == want


def test_image_name_is_the_last_path_segment_and_exam_is_escaped():
    out = sanitize('<img src="../../etc/shot.png">', 'e"x')
    assert out.count("/img/e&quot;x/shot.png") == 2
