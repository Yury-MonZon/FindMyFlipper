#!/usr/bin/env bash
# Serves the AirTagGeneration directory over local HTTP and prints the URL
# for the most recently generated LocationMap_*.html file.
#
# OpenStreetMap's tile servers block requests with no Referer header, which
# is what browsers send for file:// URLs. Serving over HTTP fixes this.
set -euo pipefail

PORT="${1:-8000}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

latest_map="$(ls -t "$DIR"/LocationMap_*.html 2>/dev/null | head -n1 || true)"
if [[ -z "$latest_map" ]]; then
    echo "No LocationMap_*.html found in $DIR" >&2
    echo "Run RequestReport&Map.py first to generate one." >&2
    exit 1
fi

cd "$DIR"

alias_name="map.html"
ln -sf "$(basename "$latest_map")" "$alias_name"
trap 'rm -f "$alias_name"' EXIT INT TERM

python3 -m http.server "$PORT" >/tmp/serve_map_http.log 2>&1 &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null; rm -f "$alias_name"' EXIT INT TERM

sleep 0.5

echo "http://localhost:${PORT}/${alias_name}"

wait "$server_pid"
