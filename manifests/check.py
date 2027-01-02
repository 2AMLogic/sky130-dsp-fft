#!/usr/bin/env python3
"""The checks .github/workflows/signoff.yml runs on the committed T1 record.

    manifests/check.py verdict  --klt KLT
    manifests/check.py evidence --klt KLT --klt-item9 KLT --klt-erc KLT

`verdict` grades the block manifest again and compares the output byte for byte
with manifests/sky130-dsp-fft.signoff.json. `evidence` re-attests items 2, 9 and
10 and ties the pins and reports of items 3, 4 and 11 to the stream item 2 selects.

Which checks apply follows from that stream (layout/revision.py selected). One
Git holds is read and re-attested. One the artifact store holds (issue #371) is
not in the checkout, and nothing here contacts the store: its bytes are vouched
for by the committed evidence `layout/revision.py custody` requires, and KLT must
be a grader that reads that evidence offline. See manifests/README.md, "A stream
in the artifact store".

Every KLT is a path or a name on PATH. Each envelope is checked by the pin that
produced it, hence the three. Standard library only; needs `git`.
"""

import argparse
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "layout"))
import revision  # noqa: E402

BLOCK = "manifests/sky130-dsp-fft.json"
VERDICT = "manifests/sky130-dsp-fft.signoff.json"
VENDORED_TIERS = "manifests/design-evidence-tiers.md"
BUNDLED_TIERS = "docs/design-evidence-tiers.md"  # what a verdict calls the grader's own copy


def fail(message):
    sys.exit(f"::error::{message}")


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def run(*argv, **kwargs):
    print("+", *argv, file=sys.stderr, flush=True)
    return subprocess.run([str(a) for a in argv], cwd=ROOT, **kwargs)


def bundled_checklist_hash(klt):
    """The hash of the checklist the grader KLT ships, read from its own install."""
    python = Path(shutil.which(klt) or klt).resolve().parent / "python3"
    shipped = run(python, "-I", "-c", "import klayout_tools; print(klayout_tools.__path__[0])",
                  check=True, capture_output=True, text=True).stdout.strip()
    digest = hashlib.sha256((Path(shipped) / "data/design-evidence-tiers.md").read_bytes())
    return f"sha256:{digest.hexdigest()}"


def verdict(klt):
    selection = revision.selected(ROOT)
    stored = selection["storage"] == "store"
    command = [klt, "signoff", "--manifest", BLOCK]
    env = {k: v for k, v in os.environ.items() if k != "KLT_TIERS_DOC"}
    if not stored:
        command += ["--tiers-doc", VENDORED_TIERS]
    elif (ROOT / selection["path"]).exists():
        fail(f"{selection['path']} is in the checkout: the grader would read it, and the verdict of record is the "
             "one a clean checkout gives. Remove the local copy and run this again")
    command += ["--format", "json"]
    graded = run(*command, env=env, stdout=subprocess.PIPE)
    # Exit 0 = every T1 item met; 3 = the grader ran clean but at least one item
    # is unmet. Both are valid runs. Anything else is a hard error.
    if graded.returncode not in (0, 3):
        fail(f"klt signoff exited {graded.returncode} (expected 0 or 3): manifest, checklist or cited evidence is broken")
    committed = (ROOT / VERDICT).read_bytes()
    if graded.stdout != committed:
        print(f"::error::Fresh klt signoff output differs from the committed record {VERDICT} - the committed tier "
              f"verdict is stale.\nRegenerate and commit the record in this same PR:\n  {' '.join(command)} > {VERDICT}\n"
              "---- diff (committed vs fresh), pretty-printed ----")
        pretty = [json.dumps(json.loads(b), indent=2).splitlines() for b in (committed, graded.stdout)]
        print("\n".join(difflib.unified_diff(*pretty, "committed", "fresh", lineterm="", n=1)))
        sys.exit(1)
    record = json.loads(committed)
    if stored:
        if (record["source_doc"], record["source_doc_content_hash"]) != (BUNDLED_TIERS, bundled_checklist_hash(klt)):
            fail(f"{VERDICT} was not graded against the checklist {klt} ships")
        [item] = [i for i in record["items"] if i["tier"] == "T1" and i["id"] == 2]
        if item["status"] != "met":
            fail(f"item 2 of {VERDICT} is {item['status']} ({item.get('reason')}): a stored stream is selected only "
                 "with a passing attestation and store verification")
        cited = item.get("citation") or {}
        if (cited.get("content_hash_basis") != "artifact_verification"
                or (cited.get("artifact_verification") or {}).get("layout_read") is not False
                or any(c.get("input_verified", "absent") is not None
                       for c in (cited, cited.get("artifact_binding") or {}))):
            fail(f"item 2 of {VERDICT} does not disclose that the layout was verified earlier and not read")
    print("Committed signoff record is fresh: it matches a fresh klt signoff run.")
    print(f"tier verdict of record: {record['tier']} (T1 items met: {record['t1_met_count']}/{record['t1_item_count']})")


def check_erc(klt, report, selection):
    """`klt erc --check` re-hashes the stream, the spec and the deck REPORT names.
    Without the stream it still checks the other two."""
    checked = run(klt, "erc", "--check", report, "--format", "json", stdout=subprocess.PIPE, text=True)
    sys.stdout.write(checked.stdout)
    if selection["storage"] != "store":
        if checked.returncode:
            fail(f"klt erc --check {report} exited {checked.returncode}")
        return
    if checked.returncode not in (0, 3):
        fail(f"klt erc --check {report} exited {checked.returncode}")
    fields = {c["field"]: c for c in json.loads(checked.stdout)["checks"]}
    stream = fields.pop("provenance.input.content_hash", {})
    if stream.get("expected") != f"sha256:{selection['sha256']}" or stream.get("actual") not in (None, stream["expected"]):
        fail(f"{report}: provenance.input.content_hash does not match")
    for field in ("provenance.spec.content_hash", "provenance.deck.content_hash"):
        if not fields.pop(field, {}).get("match"):
            fail(f"{report}: {field} does not match")
    if not all(c.get("match") for c in fields.values()):
        fail(f"{report} has drifted: {sorted(f for f, c in fields.items() if not c.get('match'))}")


def evidence(klt, klt_item9, klt_erc):
    cited = load(BLOCK)["evidence"]
    for item, checker in (("9", klt_item9), ("10", klt)):
        attestation = cited[item]["file"]
        if run(checker, "signoff", "--attest", item, "--inventory", load(attestation)["source"],
               "--check", attestation).returncode:
            fail(f"item {item}: {attestation} does not match the tree")

    selection = revision.custody(ROOT)
    if selection["storage"] == "store":
        print(f"item 2: {selection['verification']} says the store held {selection['path']} "
              f"(sha256:{selection['sha256']}) when it was verified; the layout was not read here")
    elif run("layout/attest.sh", env=dict(os.environ, FFT256_ATTEST_KLT=klt)).returncode:
        fail(f"item 2: {selection['attestation']} does not match {selection['path']}")

    # The grader compares a report with the pin beside it and grades a stale one
    # unmet, which a regenerated verdict records without complaint. So every pin and
    # every report is compared with the selected stream here. No PDK needed.
    now = revision.selected(ROOT)
    selected = f"sha256:{now['sha256']}"
    for item in ("3", "4", "11"):
        cite = cited.get(item) or []
        for part in cite if isinstance(cite, list) else [cite]:
            if not isinstance(part, dict):
                continue  # the P&R response, cited by bare path: it read a netlist
            if part.get("content_hash") != selected:
                fail(f"item {item} of {BLOCK} pins {part['file']} to {part.get('content_hash')} but "
                     f"{now['path']} is {selected}")
            revision.bound(ROOT, ROOT / part["file"], now)
    # Item 11 is a compound citation: its erc part is known by its file suffix.
    check_erc(klt_erc, next(p["file"] for p in cited["11"]
                            if isinstance(p, dict) and p["file"].endswith(".erc.report.json.gz")), selection)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    for name in ("verdict", "evidence"):
        p = sub.add_parser(name)
        p.add_argument("--klt", default="klt", help="the grading pin")
        if name == "evidence":
            p.add_argument("--klt-item9", required=True, help="the pin item 9's envelope was generated under")
            p.add_argument("--klt-erc", required=True, help="the pin the ERC report was produced under")
    args = ap.parse_args()
    if args.verb == "verdict":
        verdict(args.klt)
    else:
        evidence(args.klt, args.klt_item9, args.klt_erc)


if __name__ == "__main__":
    main()
