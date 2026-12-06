#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/layout/out"

if [[ -e "$OUT" && -n "$(ls -A "$OUT")" ]]; then
    echo "error: $OUT is not empty; move the previous run aside first" >&2
    exit 1
fi
mkdir -p "$OUT"

RESPONSE="$(mktemp "${TMPDIR:-/tmp}/pnr-response.XXXXXX")"
trap 'rm -f "$RESPONSE"' EXIT

cd "$ROOT"
klt place-and-route layout/pnr_request.json --format json >"$RESPONSE"
mv "$RESPONSE" "$OUT/pnr_response.json"
echo "response: layout/out/pnr_response.json"
