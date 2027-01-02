# AGENTS.md

Examprep is studied in: it collects nothing, so it has no run, and it sends no mail.
Its only scheduled work is the due-for-review alert (`remind.py`).
By fieldkit's `APP.md` ("An app that does less, or more") that means no run ledger and no Runs tab. The commands are `serve`, `remind` (check for due questions now), `push-test` and `push-forget`.

## Where things are

`examprep/` is the app: FastAPI and Jinja pages over SQLite, on the shared `fieldkit` library.

- `db.py`: the schema. `store.py`: every query.
- `web.py`: the read pages. `play.py` and `play_web.py`: playing a session. `review_web.py`: the review queue and reset.
- `api.py`: the importer's two upload routes, behind the Bearer key.
- `banks_web.py`: the web page that uploads a bank and its images and removes an exam. Its import is `api.save_bank`, the importer's own.
- `phone.py`: the phone app's JSON under `/api/v1`, through the same functions as the forms.
  `words.py`: every word the pages and the phone show; neither words anything itself.
- `reports.py`: the Reports page's figures across exams and its two routes, `/reports` and `/api/v1/reports`. It counts for one person and words its own sections, so it does not use `fieldkit.reports.mount`, whose `build` is given no request.
- `offline.py`: what the phone keeps to study without a connection, and the late answers it sends. The phone grades nothing and holds no picking rule: a late answer is graded here, once, under its session's ID. A timed exam is never played offline.
- Which hostnames and origins the routes accept is `fieldkit.guard`: `HostGuard` middleware in `web.py` (every route but `/health`, `/api/health` and `/metrics`) and `guard.same_origin` on the routes that write.
- `remind.py`: the due-for-review alert, on the schedule in `EXAMPREP_REMINDER`. It counts the questions a spaced repetition session would serve as due at that moment. The exam page's Due tile also counts a transcription waiting for review, which no session serves.
- Phone-only reminders use the per-device results from `fieldkit.push` and record each notification attempt. Keep the reminder lock out of the retry waits. A restart or another scheduler must respect the existing check timestamp even when the answer from Apple was lost.
- `rules.py`, `resolve.py`, `srs.py`: grading, picking, the answer rule and spaced repetition.
- `sw.js`: the script that removes the service worker the earlier app installed.
- `tests/*-oracle.json` record what the earlier TypeScript app did; the tests replay them.
- `tests/e2e_docker_test.sh` is the container smoke test CI runs.

## Before pushing

`python -m pytest -q` and the repository's lint workflow (super-linter).

## Code review rules

- No exam content may be committed: question banks, scraped HTML or images. Fixtures must be synthetic.
- Every per-user row carries a `user_id`.
- An answer or result is written once per ID, so a repeated post changes nothing.
- Every form that changes state names the session or progress mark it acts on.
- HTML from a bank is rendered only through `sanitize`.
- No route path begins `/assets/` or `/icon`: a device still holding the old service worker answers those from its cache.

## Different from the other apps, on purpose

Beyond what `APP.md` allows an app with no runs:

- `static/examprep.css` holds only the exam player's own pieces (choice buttons, the question navigator, the vote bar, bank text); none of it repeats the shared sheet. Each belongs in fieldkit once it has a macro for it.
- The previous and next links on a question page are written in `question.html`: the shared `pager` macro counts pages, not neighbours.
- `EXAMPREP_DB` and `/api/health` keep the earlier TypeScript app's database file and probe path.

## Tell fieldkit what you build

When a change adds or alters something that does not come from fieldkit (a page part, a mail
part, a helper, an API shape, an alert, how a scheduled run behaves; on the phone a view, a
modifier or a setting), open an issue before you merge:

- server or web or mail: `gh issue create -R LukeEvansTech/fieldkit --label from-app`
- phone: `gh issue create -R LukeEvansTech/fieldkit-ios --label from-app`

Title: `<app>: <what it is>`. Body: what it does, the pull request, and which other apps could
use it. Do not wait for an answer; merge as usual.

fieldkit is a public repository: no personal data, prices, customer names or cluster internals
in the issue.

Not needed for wording, prompts, sources, version pins, or a fix inside logic only this app has.

## Releasing

A merge to `main` deploys nothing. `deploy/release.sh <version> --yes` tags, waits for the image and opens the cluster pull request that pins it.
