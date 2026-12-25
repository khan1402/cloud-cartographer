#!/usr/bin/env bash
# smoke-test.sh - quick end-to-end check of the Sample application through
# the Ingress: frontend, config.js, ping, register, login, session, logout.
# Runs on the WSL laptop:  bash scripts/smoke-test.sh
#   Other address:        BASE_URL=http://host bash scripts/smoke-test.sh
# Prints PASS or FAIL per check. Exit code 1 if any check fails.
# Finishes within 60 seconds (5 s timeout per request).
#
# WARNING - do NOT run this script in a loop.
# Every register request leaks one database connection in the school's
# backend (the result of a query is never closed), also when the email
# already exists. PostgreSQL allows 100 connections. Each run costs one.
# Only a restart of the backend pod gives the connections back.
#
# One fixed test account is used. "email already exists" counts as PASS,
# so the script can run again. The password is for this test account only.
set -euo pipefail

BASE_URL="${BASE_URL:-http://app.192.168.0.122.nip.io}"
TEST_EMAIL="smoke-test@example.com"   # the backend accepts only lowercase emails
TEST_PASSWORD="smoke-test-pass"       # at least 4 characters
TEST_NAME="Smoke Test"
MAX_SECONDS=60

for tool in curl jq; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

FAILS=0
SECONDS=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s - %s\n' "$1" "$2"; FAILS=$((FAILS + 1)); }

# request METHOD PATH [JSON_BODY] [HEADER]
# Sets STATUS (HTTP code, 000 = no answer) and RESP (response body).
request() {
  local method="$1" path="$2" data="${3:-}" header="${4:-}" out
  local args=(-sS --connect-timeout 3 --max-time 5 -X "$method" -w '\n%{http_code}')
  if [[ -n "$data" ]]; then
    args+=(-H 'Content-Type: application/json' --data "$data")
  fi
  if [[ -n "$header" ]]; then
    args+=(-H "$header")
  fi
  if out="$(curl "${args[@]}" "${BASE_URL}${path}" 2>&1)"; then
    STATUS="${out##*$'\n'}"
    RESP="${out%$'\n'*}"
  else
    STATUS=000
    RESP="$out"
  fi
}

# json_ok FILTER: true if RESP is JSON and the jq filter is true
json_ok() {
  jq -e --arg email "$TEST_EMAIL" "$1" <<<"$RESP" >/dev/null 2>&1
}

echo "Smoke test against $BASE_URL"

# 1. Frontend page (index.html of the React build)
request GET /
if [[ "$STATUS" == 200 && "$RESP" == *"<title>Sample app</title>"* ]]; then
  pass "frontend page"
else
  fail "frontend page" "HTTP $STATUS"
fi

# 2. config.js from the ConfigMap: an empty API URL = same host
request GET /config.js
if [[ "$STATUS" == 200 && "$RESP" == *'window.REACT_APP_API_URL = ""'* ]]; then
  pass "config.js has the empty API URL"
else
  fail "config.js has the empty API URL" "HTTP $STATUS: ${RESP:0:80}"
fi

# 3. Backend through the /api route of the Ingress
request GET /api/ping
if [[ "$STATUS" == 200 && "$RESP" == "pong" ]]; then
  pass "/api/ping"
else
  fail "/api/ping" "HTTP $STATUS: ${RESP:0:80}"
fi

# 4. Register (leaks one database connection, see the header)
body="$(jq -nc --arg n "$TEST_NAME" --arg e "$TEST_EMAIL" --arg p "$TEST_PASSWORD" \
  '{name: $n, email: $e, password: $p}')"
request POST /api/register "$body"
if [[ "$STATUS" == 200 ]] && json_ok '.success == true'; then
  pass "register (new account)"
elif [[ "$STATUS" == 400 ]] && json_ok 'any(.errors[]; . == "email already exists")'; then
  pass "register (account already exists)"
else
  fail "register" "HTTP $STATUS: ${RESP:0:120}"
fi

# 5. Login: the token comes in the JSON body
body="$(jq -nc --arg e "$TEST_EMAIL" --arg p "$TEST_PASSWORD" '{email: $e, password: $p}')"
request POST /api/login "$body"
token=""
if [[ "$STATUS" == 200 ]] && json_ok '.success == true and (.token | type == "string")'; then
  token="$(jq -r '.token' <<<"$RESP")"
  pass "login"
else
  fail "login" "HTTP $STATUS: ${RESP:0:120}"
fi

# 6. Session: the raw token in the Authorization header (no "Bearer").
# The email check matters: when the database fails, the backend still
# answers 200, but with an empty user.
if [[ -z "$token" ]]; then
  fail "session with the token" "no token from login"
else
  request GET /api/session "" "Authorization: $token"
  # shellcheck disable=SC2016  # $email is a jq variable, not a bash one
  if [[ "$STATUS" == 200 ]] && json_ok '.success == true and .user.email == $email'; then
    pass "session with the token"
  else
    fail "session with the token" "HTTP $STATUS: ${RESP:0:120}"
  fi
fi

# 7. Logout
request GET /api/logout
if [[ "$STATUS" == 200 ]]; then
  pass "logout"
else
  fail "logout" "HTTP $STATUS"
fi

if (( SECONDS > MAX_SECONDS )); then
  fail "duration" "${SECONDS}s, limit ${MAX_SECONDS}s"
fi

echo "---"
if (( FAILS > 0 )); then
  echo "RESULT: $FAILS check(s) FAILED (${SECONDS}s)"
  exit 1
fi
echo "RESULT: all checks passed (${SECONDS}s)"
