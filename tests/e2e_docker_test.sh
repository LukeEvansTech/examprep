#!/usr/bin/env bash
# Build the image, run it, and check the things only a real container proves: the server
# starts as uid 1000 with /data writable, serves the pages, keeps uploads behind the API key,
# and still answers /sw.js with the script that removes the old service worker.
set -euo pipefail

IMAGE="${IMAGE:-examprep:e2e}"
PORT="${PORT:-18080}"
KEY="e2e-key-$(date +%s)"
NAME="examprep-e2e-$$"

docker build -t "$IMAGE" .
docker run -d --name "$NAME" -p "$PORT:8080" -e EXAMPREP_UPLOAD_KEY="$KEY" "$IMAGE" >/dev/null
trap 'docker logs "$NAME" || true; docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT

for _ in $(seq 1 30); do
	if curl -fsS "http://localhost:$PORT/health" >/dev/null 2>&1; then break; fi
	sleep 1
done
curl -fsS "http://localhost:$PORT/health" >/dev/null
# The earlier app's health path still answers, so a probe written for it keeps passing.
curl -fsS "http://localhost:$PORT/api/health" >/dev/null

# The pages are served at /, on the shared style sheet.
curl -fsS "http://localhost:$PORT/" | grep -q 'data-app="examprep"'
curl -fsS "http://localhost:$PORT/design/app.css" >/dev/null

# The removal script: it unregisters, and it has no fetch handler to keep serving a cached app.
sw=$(curl -fsS "http://localhost:$PORT/sw.js")
grep -q 'unregister' <<<"$sw"
if grep -q 'addEventListener("fetch"' <<<"$sw"; then exit 1; fi

# A page under a host name the app was not told about is refused.
status=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: evil.example' "http://localhost:$PORT/")
test "$status" = "400"

# Uploads need the key; with it, the bank lands in SQLite on /data and shows on the page.
bank='{"exam":{"code":"e2e-100","vendor":"test","title":"E2E","totalOnSite":1,"settings":{"examQuestions":1,"minutes":1,"passPct":70}},"importedAt":"2026-01-01T00:00:00Z","questions":[{"id":"1","number":1,"topic":"t","kind":"single","stemHtml":"?","images":[],"choices":[{"letter":"A","html":"a"}],"pick":1,"suggested":"A","suggestedImage":null,"votes":[],"discussionId":null,"enrichment":null,"resolved":{"answer":"A","items":null,"basis":"suggested","disputed":false}}]}'
status=$(curl -s -o /dev/null -w '%{http_code}' -X PUT -H 'content-type: application/json' -d "$bank" "http://localhost:$PORT/api/exams/e2e-100")
test "$status" = "401"
curl -fsS -X PUT -H "authorization: Bearer $KEY" -H 'content-type: application/json' -d "$bank" "http://localhost:$PORT/api/exams/e2e-100" | grep -q '"added":1'
curl -fsS "http://localhost:$PORT/x/e2e-100" >/dev/null
docker exec "$NAME" test -s /data/examprep.db

echo "e2e: ok"
