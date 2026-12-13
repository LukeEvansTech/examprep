# AGENTS.md

## Where things are

`examprep/` is the app: FastAPI and Jinja pages over SQLite, on the shared `fieldkit` library.

- `db.py`: the schema. `store.py`: every query.
- `web.py`: the read pages. `play.py` and `play_web.py`: playing a session. `review_web.py`: the review queue and reset.
- `api.py`: the importer's two upload routes, behind the Bearer key.
- `phone.py`: the phone app's JSON under `/api/v1`, through the same functions as the forms.
  `words.py`: every word the pages and the phone show; neither words anything itself.
- Which hostnames and origins the routes accept is `fieldkit.guard`: `HostGuard` middleware in `web.py` (every route but `/health`, `/api/health` and `/metrics`) and `guard.same_origin` on the routes that write.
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

Examprep is studied in, not run on a schedule: it has no sweep, no run ledger, and sends no alert or mail.
So against fieldkit's `APP.md`:

- No Runs or Notifications tab, no scheduler, and `serve` is the only command.
- Status, runs, health and metrics are the shared ones, mounted for an app with no runs (`ledger=False`, no last-success gauge), so the cluster has no last-success alert for Examprep. The device routes go in before `api.mount` so the copy behind `guard.same_origin` is the one that answers.
- `static/examprep.css` holds only the exam player's own pieces (choice buttons, the question navigator, the vote bar, bank text); none of it repeats the shared sheet. Each belongs in fieldkit once it has a macro for it.
- The previous and next links on a question page are written in `question.html`: the shared `pager` macro counts pages, not neighbours.
- `EXAMPREP_DB` and `/api/health` keep the earlier TypeScript app's database file and probe path.

## Releasing

A merge to `main` deploys nothing. `deploy/release.sh <version> --yes` tags, waits for the image and opens the cluster pull request that pins it.
