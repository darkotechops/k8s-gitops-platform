#!/usr/bin/env bash
# Smoke test a running shortener: readiness, create a link, redirect, metrics.
set -euo pipefail

BASE_URL="${1:-http://localhost:8080}"

echo "1) waiting for readiness"
for i in $(seq 1 15); do
  curl -fsS "$BASE_URL/readyz" && echo && break
  [ "$i" = 15 ] && { echo "not ready after 15s"; exit 1; }
  sleep 1
done

echo "2) create a link"
CODE=$(curl -fsS -X POST "$BASE_URL/links" -H 'content-type: application/json' \
  -d '{"url":"https://example.com/smoke"}' \
  | python3 -c 'import sys, json; print(json.load(sys.stdin)["code"])')
echo "   code=$CODE"

echo "3) follow the redirect"
STATUS=$(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/$CODE")
LOCATION=$(curl -s -o /dev/null -w '%{redirect_url}' "$BASE_URL/$CODE")
[ "$STATUS" = "307" ] || { echo "expected 307, got $STATUS"; exit 1; }
[ "$LOCATION" = "https://example.com/smoke" ] || { echo "wrong location: $LOCATION"; exit 1; }
echo "   307 -> $LOCATION"

echo "4) metrics"
curl -fsS "$BASE_URL/metrics" | grep -q 'route="/links",status="201"'
echo "   metrics OK"

echo "SMOKE TEST PASSED"
