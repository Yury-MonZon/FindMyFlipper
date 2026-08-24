#!/usr/bin/env bash
# One-shot runner: makes sure the anisette Docker server is up, fetches
# reports and rebuilds the map, then serves it over local HTTP.
# The anisette container is only needed for the fetch, so it's stopped right
# after that step regardless of who started it -- it's cheap to start again
# next run. Ctrl+C tears down the map server.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

CONTAINER_NAME="anisette-v3"
server_pid=""
tmp_out=""
cleaned_up=0

cleanup() {
    [[ "$cleaned_up" -eq 1 ]] && return
    cleaned_up=1
    echo
    if [[ -n "$server_pid" ]]; then
        kill "$server_pid" 2>/dev/null
        wait "$server_pid" 2>/dev/null
    fi
    [[ -n "$tmp_out" ]] && rm -f "$tmp_out"
}
trap cleanup EXIT INT TERM

# 1. Make sure the anisette server container is up.
if docker ps --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; then
    echo "$CONTAINER_NAME already running."
else
    if docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; then
        echo "Starting existing $CONTAINER_NAME container..."
        docker start "$CONTAINER_NAME" >/dev/null
    else
        echo "Creating $CONTAINER_NAME container..."
        docker run -d --restart always --name "$CONTAINER_NAME" -p 6969:6969 dadoum/anisette-v3-server:latest >/dev/null
    fi

    echo -n "Waiting for anisette server on :6969"
    ready=0
    for _ in $(seq 1 30); do
        # Check for real anisette JSON, not just a 200 -- right after
        # provisioning the server can briefly answer 200 with an empty body.
        body="$(curl -sf http://localhost:6969 2>/dev/null)"
        if [[ -n "$body" ]] && grep -q "X-Apple-I-MD" <<<"$body"; then
            ready=1
            break
        fi
        echo -n "."
        sleep 1
    done
    if [[ "$ready" -eq 1 ]]; then
        echo " ready."
        sleep 2  # grace period: still occasionally flaky for a moment after first success
    else
        echo " timed out waiting, continuing anyway."
    fi
fi

# 2. Fetch reports and rebuild the map (trusted-device 2FA by default).
# Retried because Apple returning a 401 with an empty body (expired cached
# searchPartyToken) or a freshly (re)started anisette server briefly
# answering empty both surface identically as "Expecting value: line 1
# column 1 (char 0)" in RequestReport&Map.py -- and it swallows that
# without failing, so we detect the message ourselves. First retries just
# wait it out (covers the anisette warm-up race); the last attempt forces
# a fresh iCloud login (-r), which is the real fix for an expired token and
# may prompt you for a 2FA code.
echo "Fetching reports and generating map..."
tmp_out="$(mktemp)"
max_attempts=3
for attempt in $(seq 1 "$max_attempts"); do
    extra_args=()
    if [[ "$attempt" -eq "$max_attempts" ]]; then
        echo "Final attempt: forcing a fresh iCloud login (may prompt for a 2FA code)..."
        extra_args=(-r)
    fi
    "$DIR/venv/bin/python3" "RequestReport&Map.py" -t "${extra_args[@]}" "$@" 2>&1 | tee "$tmp_out"
    if grep -q "Expecting value" "$tmp_out"; then
        if [[ "$attempt" -lt "$max_attempts" ]]; then
            echo "Fetch failed (stale token or anisette not warmed up), retrying (attempt $((attempt + 1))/$max_attempts)..."
            sleep 3
        else
            echo "Still failing after $max_attempts attempts; serving last known map."
        fi
    else
        break
    fi
done
rm -f "$tmp_out"
tmp_out=""

# 3. The anisette server isn't needed to serve a static map -- stop it now.
echo "Stopping $CONTAINER_NAME (not needed while serving the map)..."
docker stop "$CONTAINER_NAME" >/dev/null 2>&1

# 4. Serve the map and print its URL; blocks until Ctrl+C.
"$DIR/serve_map.sh" &
server_pid=$!
wait "$server_pid"
