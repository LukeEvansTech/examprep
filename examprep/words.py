"""Every word the pages and the phone's JSON show about progress, play and results.

The templates read these as ``w`` and ``phone`` sends the same strings, so the phone never
words anything itself. Mode names are ``play.MODE_NAME``; where an answer comes from is
``views.BASIS``.
"""

from __future__ import annotations

UNDESCRIBED_IMAGE = "Image without a description"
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
POSITION, SCORE = "{number} / {total}", "{right} / {total} ({pct}%)"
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
    "say": "What people say",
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
MARK_TONES = {
    "flagged": "plain",
    "noted": "plain",
    "disputed": "warn",
    "needsReview": "warn",
}
LAST_TRY_TONES = {"ok": "ok", "bad": "bad", "": "plain"}
# Page and screen titles; "settings" is the phone's own screen.
TITLES = {
    "exams": "Exams",
    "questions": "Questions",
    "review": "Review transcriptions",
    "settings": "Settings",
}
NOTIFICATIONS = "Notifications"  # the web page of sent alerts; the phone words its own
REPORTS = "Reports"  # the tab and page of figures across exams
ALL_EXAMS = "All exams"  # the first breadcrumb and the error page's button
# The exam page's sections.
HEADINGS = {
    "practise": "Practise",
    "by_topic": "By topic",
    "history": "Exam history",
    "start_over": "Start over",
}
BROWSE_ALL = "Browse and search all questions"
TOPIC_SEEN = "Seen"  # the topic table's column
NO_EXAMS = "No exams uploaded yet."
NO_EXAMS_LINE = (
    "Upload a question bank, or let the importer send one; once one arrives it appears"
    " here."
)
NO_BANK = "This exam has no questions yet. Upload its bank."
NO_HISTORY = (
    "No exams taken yet. A timed exam, once taken, is listed here with its score."
)
NOTHING_TO_REVIEW = "Nothing to review."
SEARCH_PROMPT = "Search text, or #number"
EXAM_SEARCH_PROMPT = "Exam code or title"
FILTER_LABEL = "Filter"
# The question list's filters, ``views.FILTERS`` in order.
FILTER_LABELS = {
    "all": "All",
    "unseen": "Unseen",
    "wrong": "Wrong",
    "right": "Right",
    "flagged": "Flagged",
    "disputed": "Disputed",
    "notes": "Notes",
}
DUE_ALERT = "Due for review"  # the reminder's title, before the count
OFFLINE_STUDY = {
    "ready": "Ready for offline study",
    "saving": "Saving for offline study",
    "incomplete": "Some questions or diagrams may be missing offline. Timed exams need a connection.",
    "retry": "Retry download",
}
NAVIGATOR = "Go to question"
CLOSE = "Close"  # the phone's navigator sheet
REVIEW_LEAD = (
    "A hotspot or drag-drop question counts in practice only once its transcribed answers"
    " are confirmed."
)
REVIEW_HOW = (
    "Check each transcribed selection against the images. Answers start as the resolved"
    " answer (the docs win where they disagree with ExamTopics)."
)
DOCS_DIFFER = "docs differ from ExamTopics"
ANSWER_IMAGE = "ExamTopics answer image"
# The badges on a review option: label and tone.
REVIEW_BADGES = {
    "examtopics": {"label": "ExamTopics", "tone": "plain"},
    "docs": {"label": "docs", "tone": "ok"},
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
        "text": (
            "Shows the answer and explanation as soon as you pick, "
            "or check a choose-several answer."
        ),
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


MANAGE_BANKS = "Question banks"
BANK_FILE, UPLOAD_BANK = "Bank file (JSON)", "Upload bank"
BANK_NOTE = (
    "A new exam is added. For one already here, questions are matched by ID: your progress"
    " stays, and questions missing from the file are archived."
)
EXAM, IMAGES = "Exam", "Images"
IMAGE_FILES, UPLOAD_IMAGES = "Image files", "Upload images"
IMAGE_NOTE = (
    "PNG, JPEG, GIF or WebP, up to 8 MB each, named as the bank names them."
    " Several at once is fine."
)
REMOVE_EXAM = "Remove"
NO_FILE = "Choose a file first."
UPLOAD_TOO_LARGE = "That upload is too large. Send fewer or smaller files."
UPLOAD_NO_LENGTH = "The upload did not say how large it is."
BANK_NOT_JSON = "That file is not JSON. Nothing was changed."
BANK_WRONG_SHAPE = (
    "That file is not a question bank: it needs an exam with a code, an import time, and"
    " questions that each have an ID, a number, choices and a resolved answer. Nothing was"
    " changed."
)
BANK_CONFLICT = (
    "Two questions share an ID, or one belongs to another exam. Nothing was changed."
)
BANK_DETAILS = "the exam's details"


def counted_question(n: int) -> str:
    """A question named inside a sentence."""
    return f"question {n}"


def bank_unusable(where: str, why: str) -> str:
    """A bank a page could not be built from."""
    return f"The pages cannot show {where} ({why}). Nothing was changed."


def bank_saved(code: str, done: dict[str, int]) -> str:
    """What an upload did, ``done`` as ``store.import_bank`` counts it."""
    line = f"{code.upper()} saved: {counted(done['updated'], 'question', 'questions')}"
    extra = [f"{done[k]} {word}" for k, word in _BANK_COUNTS if done[k]]
    return f"{line} ({', '.join(extra)})." if extra else f"{line}."


_BANK_COUNTS = (("added", "new"), ("archived", "archived"))


def _names(names: list[str]) -> str:
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def images_saved(code: str, n: int) -> str:
    """What an image upload did."""
    return f"{counted(n, 'image', 'images')} saved for {code.upper()}."


def images_refused(names: list[str]) -> str:
    """Files that were not stored."""
    return f"Not stored, as not an image or not a plain name: {_names(names)}."


def images_too_large(names: list[str]) -> str:
    """Files over ``banks_web.MAX_IMAGE``, which were not stored."""
    return f"Not stored, as larger than 8 MB: {_names(names)}."


def images_missing(names: list[str]) -> str | None:
    """Images the bank names that are not here."""
    if not names:
        return None
    return f"{counted(len(names), 'image is', 'images are')} still to upload: {_names(names)}."


def remove_prompt(code: str, questions: int, answers: int, again: bool = False) -> str:
    """The confirmation before an exam is removed; ``again`` when it changed since it was asked."""
    head = "This exam changed since you were asked. " if again else ""
    return head + (
        f"Remove {code.upper()}? That deletes its {counted(questions, 'question', 'questions')}"
        f" and images, your {counted(answers, 'answer', 'answers')}, schedule, history and flags,"
        " and your notes, own answers and confirmed transcriptions in it. It cannot be undone."
    )


def no_match(query: str, noun: str = "question") -> str:
    """The empty list a search or filter left, naming the search."""
    query = query.strip()
    return f"No {noun} matches “{query}”." if query else f"No {noun} matches."


def imported(count: int, total: int) -> str:
    """How much of an exam's bank is here."""
    return f"{count} of {total} questions imported"


def resume(mode: str, answered: int | str, total: int | str) -> str:
    """The exam page's line about the open session."""
    name = mode.lower()
    article = "An" if name[:1] in "aeiou" else "A"
    return f"{article} {name} session is in progress ({answered}/{total} answered)."


def tone(ok: bool) -> str:
    """The colour of a right/wrong or pass/fail word."""
    return "ok" if ok else "bad"


def qnum(n: int) -> str:
    """A question's short label."""
    return f"Q{n}"


def square(n: int, answered: bool, marked: bool) -> str:
    """The spoken label of a navigator square."""
    return (
        f"Question {n}"
        + (", answered" if answered else "")
        + (", marked" if marked else "")
    )


def counted(n: int, one: str, many: str) -> str:
    """A count with its noun."""
    return f"{n} {one if n == 1 else many}"


def pass_at(ok: bool, pct: int) -> str:
    """An exam result against its pass mark, worded so the mark reads as the bar."""
    return f"{'Passed' if ok else 'Failed'} · pass mark {pct}%"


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
    return POSITION.format(number=index + 1, total=total)


def time_left(clock: str) -> str:
    """The exam's timer, ``clock`` as ``play.clock_text`` writes it."""
    return f"{clock} left"


def choose(n: int) -> str | None:
    """The line over a "choose N" question; ``None`` for a single answer."""
    return f"Choose {n}." if n > 1 else None


def show_label(ready: bool) -> str:
    """The study button: checks a "choose N" answer once all N are picked."""
    return "Check answer" if ready else SHOW_ANSWER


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
    return SCORE.format(right=right, total=total, pct=pct)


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


QUESTION_CHANGED = "The question changed. Reload it or update the app."


# The player's words for a session the phone plays by itself. It fills in the braces.
OFFLINE = {
    "position": POSITION,
    "score": SCORE,
    "previous": PREVIOUS,
    "next": NEXT,
    "finish": FINISH,
    "show_answer": show_label(False),
    "check_answer": show_label(True),
    "done": DONE,
    "unanswered": UNANSWERED,
    "right": {"text": outcome(True), "result": right_word(True), "tone": tone(True)},
    "wrong": {"text": outcome(False), "result": right_word(False), "tone": tone(False)},
    "none": {"text": outcome(None), "result": right_word(False), "tone": tone(False)},
}
