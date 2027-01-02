# examprep

A self-hosted exam practice app in the style of the old VCE players, for working through
certification question banks on a Mac or an iPhone.

- **Exam mode**: timed, with mark-for-review and a question grid. It is scored only at the end, with pass/fail and a review screen.
- **Study mode**: the answer and an explanation appear as soon as you pick; a choose-several answer waits until you check it.
- **Spaced repetition** (FSRS) and **weak spots** (questions you last got wrong or flagged).
- **A reminder** when questions are due for review, on a schedule you set, to the phone app or any [Apprise](https://github.com/caronc/apprise) channel.
- **Question browser** with search and filters, a per-topic dashboard and exam history.
- **Reports** across every exam: how much of each bank you have seen, timed scores against the pass mark, the weakest topics, answers per week and the reviews coming up.
- **Disputed answers**: each question shows where its answer came from (the bank's own answer, community votes, or the cited docs). You can override any answer, and the overrides are counted as "our votes".
- **Hotspot questions** are interactive, with a review queue for transcriptions.
- **Rendered by the server**: a session resumes on any device. The pages need a connection; the phone app can study without one.
- **Sign-in** is left to whatever sits in front of it (a gateway or reverse proxy). The app itself has none and keeps one person's progress.

The repository holds code only. Question banks are uploaded to a running instance through
its web page or API and stored in its database; none are committed here.

## Quickstart (local)

```sh
pip install -r requirements.txt
EXAMPREP_UPLOAD_KEY=dev-key python -m examprep serve   # http://localhost:8080
```

## Configuration

| Variable                 | Purpose                                                                                                        |
| ------------------------ | -------------------------------------------------------------------------------------------------------------- |
| `HOST`, `PORT`           | Listen address and port (`127.0.0.1` and `8080` locally; the image listens on `0.0.0.0`).                      |
| `EXAMPREP_DB`            | SQLite path. The image uses `/data/examprep.db`.                                                               |
| `EXAMPREP_UPLOAD_KEY`    | Bearer key for bank and image uploads. Unset disables uploads.                                                 |
| `EXAMPREP_PUBLIC_URL`    | Public origin, e.g. `https://examprep.example.com`. The pages answer only under its host or localhost.         |
| `EXAMPREP_ALLOWED_HOSTS` | More hostnames the pages answer to, comma separated.                                                           |
| `EXAMPREP_SIGN_OUT_URL`  | Where the sign-in in front of the app signs people out, e.g. `/oauth2/logout`. Set, it adds a "Sign out" link. |
| `EXAMPREP_TZ`            | Time zone for dates on the pages and for the reminder (default `Europe/London`).                               |
| `EXAMPREP_REMINDER`      | When to check for questions due for review, as a cron expression, e.g. `0 8 * * *`. Unset sends no reminder.   |
| `APPRISE_URLS`           | Apprise channels for alerts. Optional: the phone app needs only the `APNS_*` settings.                         |
| `APNS_*`                 | `APNS_KEY_ID`, `APNS_TEAM_ID`, `APNS_PRIVATE_KEY` (or `_B64`) and `APNS_TOPIC`: alerts to the phone app.       |

A request under any other hostname gets a plain-text 400 (`Invalid host`), so set `EXAMPREP_PUBLIC_URL` or
`EXAMPREP_ALLOWED_HOSTS` wherever the app is not reached as localhost. A hostname with non-ASCII letters is written in its `xn--` form, or the app refuses to start. `/health`, `/api/health` and `/metrics` answer under any hostname.

`GET /health` says the process is up. `GET /metrics` (Prometheus text, open under any hostname like `/health`) gives `examprep_info{version}`, `examprep_questions_loaded`, `examprep_sessions_in_progress` and `examprep_last_activity_timestamp_seconds` (newest answer or result, 0 if none); there is no last-success gauge because the app keeps no record of runs.

## Uploading a bank

On the web, "Question banks" (`/banks`) uploads a bank file and its images, lists the exams and
removes one. These pages take no key, so they rely on the sign-in in front of the app like every
other page. A file is refused, and nothing changes, if the app could not show the exam or
one of its questions from it. An image over 8 MB is refused; the others sent with it are kept.

A script uses the importer's routes instead:

`PUT /api/exams/<code>` with `Authorization: Bearer $EXAMPREP_UPLOAD_KEY` and a JSON bank
(`examprep/api.py` checks its shape). Re-uploads merge by question ID, so progress survives and
removed questions are archived. Images go to `PUT /api/exams/<code>/images/<name>`. The key is
the only check on these two routes besides the hostname, so they can sit outside a gateway sign-in; send them under the public hostname.

## Phone app

`/api/v1` is the JSON a phone app reads and writes: exams, an exam's page, the question list and
a question, the open session (`/api/v1/exams/<code>/session`) and its moves, the review queue
and a reset (`examprep/phone.py`), and the Reports page's sections at `/api/v1/reports`
(`examprep/reports.py`). It has no sign-in of its own and must sit behind the gateway
sign-in, never on the importer's open route. `tests/fixtures/phone/` holds one example answer
per route, from an invented exam.

To study without a connection, the phone keeps `GET /api/v1/exams/<code>/offline/questions` and
`offline/picks`, and sends each answer later with `PUT /api/v1/exams/<code>/answers/<session>/<question>`.
The server grades it then, and sending it twice counts once (`examprep/offline.py`).

A phone registers for notifications with `PUT /api/v1/devices/<token>` and withdraws with
`DELETE` (the shared `fieldkit` routes, kept in the `fk_devices` table), and reads
`/api/v1/notifications`. Two things send one: the reminder of questions due for review
(`EXAMPREP_REMINDER`), and a crash or hang the phone app reported to `POST /api/v1/diagnostics`.
`python -m examprep remind` checks for due questions now, and `python -m examprep push-test` sends
every registered phone a test alert.

For a scheduled reminder sent only to phones, Examprep checks again after 15 minutes and
then 30 more if all attempts failed before connecting or received a temporary refusal.
It counts due questions again and stops before the next scheduled time. If any phone
accepted the reminder or its reply was lost, there is no automatic retry. No retries are
added for Apprise, the manual command or a missed check made at startup.

A restart cancels pending waits. To avoid sending the same phone reminder twice, Examprep
records the attempt before contacting Apple. A crash during that step can cost a reminder.
A scheduled time that passed while the app was down still gets one check at startup.
If that check cannot make any connection, a later restart can try again. A manual phone
attempt ends a pending retry, even when the manual attempt could not connect. After a
sleep past the next scheduled time, the app checks the latest period once.

A phone that has not opened the app for 90 days is dropped at the next send and registers again
when it is opened. `APNS_KEEP_DAYS` changes the number of days; `0` keeps every phone.
`python -m examprep push-forget a1b2c3d4` removes the one phone whose token starts with those
characters, which `push-test` shows.

## Development

```sh
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
./tests/e2e_docker_test.sh   # builds the image and smoke-tests the container
```

## Licence

Apache-2.0.
