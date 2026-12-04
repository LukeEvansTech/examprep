"""Every word the pages and the phone's JSON show about progress, play and results.

The templates read these as ``w`` and ``phone`` sends the same strings, so the phone never
words anything itself. Mode names are ``play.MODE_NAME``; where an answer comes from is
``views.BASIS``.
"""

from __future__ import annotations

NO_MATCH = "No questions match."
NO_SESSION = "No session is in progress."
DISPUTED = "Disputed"
ALL_TOPICS = "All topics"
NOT_SEEN = "—"  # a topic with no attempt yet, or an attempt with no questions
UNANSWERED = "unanswered"
ABANDON = "A session is in progress. Abandon it and start a new one?"
ABANDON_YES = "Abandon and start"
PREVIOUS, NEXT, FINISH, SHOW_ANSWER = "Previous", "Next", "Finish", "Show answer"
SAVE_NOTE, SAVE_ANSWER, CLEAR_ANSWER = "Save note", "Save", "Clear"
CONFIRM_REVIEW, REJECT_REVIEW = "Confirm", "Not right: keep it out"
RESET = "Reset progress"
COUNT_LABEL, MINUTES_LABEL = "Questions", "Minutes"
TOPIC_LABEL = "Topic filter, for every mode"
RESET_NOTE = (
    "Clears your answers, schedule, flags, history and any open session. Your notes and own"
    " answers stay."
)
DONE, FINISH_YES = "Done", "Finish the exam"
SEE_ITEMS = "see the marked items"  # the answer line of a revealed item question
SEE_ITEMS_BELOW = "see the items below"  # the same on the question page
ANSWER_BADGE, FLAGGED = "Answer", "Flagged"
NOT_REVIEWED = (
    "This transcription has not been reviewed yet, so the question does not count in"
    " practice."
)
# The panel under a revealed question, and on a question's page.
REVEAL = {
    "suggested": "ExamTopics said",
    "suggested_image": "answer image",
    "docs": "Docs say",
    "no_votes": "no votes",
    "no_ours": "none yet",
    "override": "Your override",
    "why": "Why",
    "notes": "My notes",
    "answer": "My answer",
    "answer_field": "I think it’s",
}
# The question list: a question's last try and its marks.
LAST_TRY = {"ok": "Right", "bad": "Wrong", "": "Unseen"}
MARKS = {
    "flagged": "Flagged",
    "noted": "Note",
    "disputed": "Disputed",
    "needsReview": "Needs review",
}
TILES = {
    "seen": "Seen",
    "accuracy": "Last-try accuracy",
    "due": "Due",
    "weak": "Weak",
}
# What the exam page offers, card by card: the ``start`` value of each button and its label.
MODES = [
    {
        "key": "exam",
        "title": "Exam",
        "text": "Timed, and scored only at the end.",
        "buttons": [{"start": "exam", "label": "Start exam"}],
    },
    {
        "key": "study",
        "title": "Study",
        "text": "Shows the answer and explanation as soon as you pick.",
        "buttons": [
            {"start": "study", "label": "Shuffled"},
            {"start": "study-number", "label": "In order"},
        ],
    },
    {
        "key": "srs",
        "title": "Spaced repetition",
        "text": "{due} due, topped up with new questions.",
        "buttons": [{"start": "srs", "label": "Start"}],
    },
    {
        "key": "weak",
        "title": "Weak spots",
        "text": "Questions you last got wrong or flagged ({weak}).",
        "buttons": [{"start": "weak", "label": "Start"}],
    },
]


def imported(count: int, total: int) -> str:
    """How much of an exam's bank is here."""
    return f"{count} of {total} questions imported"


def resume(mode: str, answered: int, total: int) -> str:
    """The exam page's line about the open session."""
    return f"A {mode.lower()} session is in progress ({answered}/{total} answered)."


def to_review(n: int) -> str | None:
    """The exam page's line about the review queue; ``None`` when it is empty."""
    if not n:
        return None
    if n == 1:
        return "1 transcribed question waits to be reviewed before it counts."
    return f"{n} transcribed questions wait to be reviewed before they count."


def pass_word(ok: bool) -> str:
    """An exam result."""
    return "Pass" if ok else "Fail"


def topic_word(ok: bool) -> str:
    """A topic's score against the pass mark."""
    return "Pass" if ok else "Below pass mark"


def right_word(ok: bool) -> str:
    """One question on the results page."""
    return "Right" if ok else "Wrong"


def outcome(ok: bool | None) -> str:
    """A revealed question: ``None`` when nothing was picked."""
    if ok is None:
        return "Not answered (counts as a miss)"
    return "Correct" if ok else "Incorrect"


def position(index: int, total: int) -> str:
    """Where the session is, ``index`` counted from 0."""
    return f"{index + 1} / {total}"


def time_left(clock: str) -> str:
    """The exam's timer, ``clock`` as ``play.clock_text`` writes it."""
    return f"{clock} left"


def choose(n: int) -> str | None:
    """The line over a "choose N" question; ``None`` for a single answer."""
    return f"Choose {n}." if n > 1 else None


def mark_label(marked: bool) -> str:
    """The exam's mark button."""
    return "Marked (tap to unmark)" if marked else "Mark for review"


def flag_label(flagged: bool) -> str:
    """The flag button."""
    return "Remove flag" if flagged else "Flag for weak-spot practice"


def end_exam(answered: int, total: int) -> str:
    """The navigator's end button."""
    return f"End exam ({answered}/{total})"


def finish_prompt(left: int) -> str | None:
    """Asked before an exam with unanswered questions finishes; ``None`` when none are left."""
    return f"{left} unanswered. Finish anyway?" if left else None


def score(right: int, total: int, pct: int) -> str:
    """A finished session's score."""
    return f"{right} / {total} ({pct}%)"


def finished(mode: str) -> str:
    """The results page's heading."""
    return f"{mode} finished"


def reset_prompt(n: int, again: bool = False) -> str:
    """The confirmation before a reset; ``again`` when the progress changed since it was asked."""
    head = "Your progress changed since you were asked. " if again else ""
    return head + (
        f"Reset all progress in this exam? That deletes {n} answers, cards and results, the"
        " flags and any open session. Your notes and own answers stay."
    )


def community(n: int) -> str:
    """The heading of ExamTopics' votes."""
    return f"Community ({n} vote{'' if n == 1 else 's'})"


def ours(n: int) -> str:
    """The heading of the app's own votes."""
    return f"Our votes ({n})"


def why_note(review: str | None) -> str:
    """Where an explanation comes from."""
    return "AI-written from the docs" + ("" if review == "reviewed" else ", unreviewed")


def shown(n: int, total: int) -> str:
    """How many questions the list shows."""
    return f"{n} of {total} shown"
