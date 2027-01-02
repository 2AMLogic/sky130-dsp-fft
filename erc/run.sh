#!/bin/sh
# T1 item 11 (power delivery, structural): the `klt erc` supply check of the
# committed routed stream under the committed supply spec (issue #20).
#
# Tool versions used for the committed report (also recorded in the report's
# provenance):
#   klayout-tools 0.10.0 (PyPI release), the pin that grades the verdict record
#   KLayout 0.30.14 (the klayout wheel that build resolves)
#
# Run from anywhere; the script cds to the repository root. Three forms:
#
#   FFT256_ERC_FORCE=1 erc/run.sh   # fresh check from an evidence checkout
#   erc/run.sh --check             # re-hash the stream, spec and deck the report names
#   erc/run.sh --generate-spec     # print the generator's half of the spec
#
# The fresh check is one single-threaded KLayout run: about 15 minutes and
# 6 GB on a shared builder worker (see erc/README.md). The report is
# published only when every supply rule item 11 grades is clean and both
# declared ties were checked; each failing report is kept in its own scratch
# directory.
#
# The stream is the one item 2 of the block manifest selects when this starts. A
# report is checked or published only if it is of that stream and the record still
# selects it. For any route but the historical layout/out/fft256_stream.gds.gz the
# P&R response and the report are the ones beside its stream; if the artifact store holds the stream, the first two forms first
# fetch and verify it (`klt` on PATH, KLT_ARTIFACT_BROKER) and stop if they cannot.
set -eu
cd "$(dirname "$0")/.."

PIN="klayout-tools==0.10.0"
SELECTION=$(python3 layout/revision.py selected)
STREAM=$(python3 layout/revision.py field "$SELECTION" path)
SPEC=erc/fft256_stream.erc.spec.json
REPORT=erc/fft256_stream.erc.report.json.gz
[ "$STREAM" = layout/out/fft256_stream.gds.gz ] || REPORT="${STREAM%/*}/${REPORT##*/}"

usage() {
    cat >&2 <<EOF
usage: $0                     run klt erc on $STREAM under $SPEC; collect $REPORT
       $0 --check            re-hash the stream, spec and deck $REPORT names
       $0 --generate-spec    print the klt erc --pnr-response half of $SPEC
env: FFT256_ERC_FORCE=1   overwrite an existing $REPORT
EOF
    exit 2
}

case "${1:-}" in
    --check)
        python3 layout/revision.py fetch "$SELECTION" > /dev/null
        # klt re-hashes the file the report names, whichever that is.
        python3 layout/revision.py bound "$REPORT" "$SELECTION"
        exec uvx --from "$PIN" klt erc --check "$REPORT" --format json
        ;;
    --generate-spec)
        exec uvx --from "$PIN" klt erc --pnr-response "${STREAM%/*}/pnr_response.json" --format json
        ;;
    "") ;;
    *) usage ;;
esac

if [ -e "$REPORT" ] && [ "${FFT256_ERC_FORCE:-0}" != 1 ]; then
    echo "error: $REPORT exists; move it aside or set FFT256_ERC_FORCE=1" >&2
    exit 1
fi

python3 layout/revision.py fetch "$SELECTION" > /dev/null

tmpdir=$(mktemp -d erc/.run-erc.XXXXXX)
candidate="$tmpdir/${REPORT##*/}"
cleanup() {
    rm -rf "$tmpdir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

rc=0
uvx --from "$PIN" klt erc "$STREAM" "$SPEC" --top fft256_stream \
    --findings-only --compact --deck sky130 --format json -o "$candidate" > /dev/null || rc=$?

# klt's exit status follows the antenna half (not_checked under
# --findings-only, exit 4) and any finding on a signal net (exit 3); item 11
# grades the supply rules only, so the verdict is read from the report.
if [ "$rc" -eq 0 ] || [ "$rc" -eq 3 ] || [ "$rc" -eq 4 ]; then
    python3 -I - "$candidate" "$SPEC" <<'PY' || rc=$?
import gzip
import json
import sys

try:
    with gzip.open(sys.argv[1], "rt", encoding="utf-8") as handle:
        report = json.load(handle)
    with open(sys.argv[2], encoding="utf-8") as handle:
        spec = json.load(handle)
except (AttributeError, EOFError, OSError, ValueError) as exc:
    sys.exit(f"error: cannot read ERC verdicts: {exc}")

supply = {entry["name"].upper() for entry in spec.get("nets", []) if entry.get("kind") == "supply"}
offending = []
for finding in report.get("erc_findings") or []:
    rule = finding.get("rule")
    if rule in ("erc.missing_tie", "erc.supply_short"):
        offending.append(finding)
    elif rule in ("erc.unconnected_net", "erc.expected_short_missing", "erc.unlabelled_conductor"):
        if any(isinstance(finding.get(f), str) and finding[f].upper() in supply for f in ("net", "other_net")):
            offending.append(finding)

coverage = report.get("erc_coverage") or {}
checked = coverage.get("checked") or []
skipped = [e for e in coverage.get("skipped") or [] if e.get("id", "").startswith("erc.missing_tie:")]
unchecked = [t["name"] for t in spec.get("ties", []) if f'erc.missing_tie:["{t["name"]}"]' not in checked]
undecidable = [e for e in coverage.get("inapplicable") or [] if e.get("reason") == "substrate_isolation_undecidable"]

problems = []
if offending:
    rules = sorted({f.get("rule") for f in offending})
    problems.append(f"{len(offending)} supply finding(s) ({', '.join(rules)})")
if skipped:
    problems.append(f"skipped tie work: {[e.get('id') for e in skipped]}")
if unchecked:
    problems.append(f"ties without a verdict: {unchecked}")
if undecidable:
    problems.append("substrate isolation undecidable")
if problems:
    print("error: ERC supply check is not clean: " + "; ".join(problems), file=sys.stderr)
    sys.exit(3)
PY
fi
[ "$rc" -ne 0 ] || python3 layout/revision.py bound "$candidate" "$SELECTION" || rc=$?

if [ "$rc" -ne 0 ]; then
    if [ -f "$candidate" ]; then
        trap - EXIT
        echo "error: ERC failed (exit $rc); report kept at $candidate" >&2
    else
        echo "error: ERC failed (exit $rc) without writing a report" >&2
    fi
    exit "$rc"
fi

if [ "${FFT256_ERC_FORCE:-0}" = 1 ]; then
    mv -f "$candidate" "$REPORT"
else
    # Publish atomically if another run has not already created the report.
    ln "$candidate" "$REPORT"
fi
echo "klt erc: supply rules clean, both ties checked -> $REPORT"
