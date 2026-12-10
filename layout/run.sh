#!/usr/bin/env bash
# Route the item-1 netlist on the Spot batch fleet (one `heavy`-image job) and
# collect the routed stream and the P&R response into layout/out/.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/layout/out"
GDS="fft256_stream.gds"

if [[ -e "$OUT" && -n "$(ls -A "$OUT")" ]]; then
    echo "error: $OUT is not empty; move the previous run aside first" >&2
    exit 1
fi

# The batch backend uploads the request's directory, so the netlist must sit
# inside it: stage the request and a copy of the netlist in a scratch dir.
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/fft256-pnr-stage.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
cp "$ROOT/netlist/fft256_stream.sky130_fd_sc_hd.v" "$STAGE/netlist.v"
python3 - "$ROOT/layout/pnr_request.json" "$STAGE/pnr_request.json" <<'PY'
import json, sys
req = json.load(open(sys.argv[1]))
req["netlist"] = "netlist.v"
json.dump(req, open(sys.argv[2], "w"), indent=2)
PY

cd "$STAGE"
klt place-and-route pnr_request.json --backend batch \
    --format json >"$STAGE/response.json"

mkdir -p "$OUT"
cp "$STAGE/.klt/place-and-route/$GDS" "$OUT/$GDS"
cp "$STAGE/response.json" "$OUT/pnr_response.json"
echo "gds: layout/out/$GDS"
echo "response: layout/out/pnr_response.json"
