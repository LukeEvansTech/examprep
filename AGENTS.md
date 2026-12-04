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
