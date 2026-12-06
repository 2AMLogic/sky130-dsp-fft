#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/layout/out"

if [[ "$*" != *--resume* && -e "$OUT" && -n "$(ls -A "$OUT")" ]]; then
    echo "error: $OUT is not empty; move the previous run aside first, or pass --resume" >&2
    exit 1
fi

RESPONSE="$(mktemp "${TMPDIR:-/tmp}/pnr-response.XXXXXX")"
trap 'rm -f "$RESPONSE"' EXIT

cd "$ROOT"
mkdir -p "$OUT"
klt place-and-route layout/pnr_request.json "$@" --format json >"$RESPONSE"
mv "$RESPONSE" "$OUT/pnr_response.json"
echo "response: layout/out/pnr_response.json"
