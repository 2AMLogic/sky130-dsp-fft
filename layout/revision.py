#!/usr/bin/env python3
"""Layout revisions: which routed stream the record selects, and how a stream
too large for Git is published (issue #371). See layout/README.md, "Streams
over 5 MB".

    layout/revision.py storage FILE            print `git` or `store` for FILE's size
    layout/revision.py publish STAGE_DIR OUT   store STAGE_DIR's stream, then write
                                               OUT (manifest, summary, neighbours)
    layout/revision.py selected [--field F]    the stream item 2 of the block
                                               manifest selects
    layout/revision.py compare REGENERATED     regenerated stream (.gds or .gds.gz)
                                               against the selected store entry

`publish` needs `git`, `klt` and a broker (KLT_ARTIFACT_BROKER). `selected` and
`compare` read the checkout alone and contact nothing. Standard library only.
"""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP = "fft256_stream"
# Fleet rule of 2027-01-01: a generated file larger than this as produced,
# before any compression, is held in the artifact store and not in Git.
GIT_LIMIT_BYTES = 5_000_000
BLOCK = "manifests/sky130-dsp-fft.json"
NETLIST = f"netlist/{TOP}.sky130_fd_sc_hd.v"
REQUEST = "layout/pnr_request.json"
MANIFEST = "artifacts.manifest.json"
SUMMARY = "summary.json"
MEDIA_TYPE = "application/x-gdsii"
SUMMARY_SCHEMA = "fft256.layout_revision/1"


def die(msg):
    sys.exit(f"error: {msg}")


def sha256(path, opener=open):
    h = hashlib.sha256()
    size = 0
    with opener(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
            size += len(block)
    return h.hexdigest(), size


def load(path, what):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        die(f"cannot read {what} {path}: {e}")


def inside(root, rel, what):
    """Resolve a repo-relative path from a record, refusing one that leaves the checkout."""
    if not isinstance(rel, str) or not rel:
        die(f"{what} is not a path")
    path = (root / rel).resolve()
    if not path.is_relative_to(root.resolve()):
        die(f"{what} {rel} is outside the checkout")
    return path


def git(root, *args):
    run = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if run.returncode:
        die(f"git {' '.join(args)} failed: {run.stderr.strip()}")
    return run.stdout.strip()


def committed(root, commit, path):
    """The bytes COMMIT holds at PATH, or None when it holds no such file."""
    run = subprocess.run(["git", "-C", str(root), "cat-file", "blob", f"{commit}:{path}"], capture_output=True)
    return None if run.returncode else run.stdout


def stream_entry(manifest_path, name):
    """The one manifest entry named NAME. Repeated entries of one digest count once."""
    manifest = load(manifest_path, "artifact manifest")
    entries = manifest.get("entries") if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        die(f"{manifest_path} has no entries")
    found = [e for e in entries if isinstance(e, dict) and e.get("name") == name]
    if len({e.get("sha256") for e in found}) != 1:
        die(f"{manifest_path} names {name} {'more than once' if found else 'nowhere'}")
    entry = found[0]
    digest, size, uri = entry.get("sha256"), entry.get("size"), entry.get("uri")
    if not (isinstance(digest, str) and len(digest) == 64 and isinstance(size, int)
            and isinstance(uri, str) and uri.startswith("artifact:") and uri.endswith(digest)):
        die(f"{manifest_path} entry {name} lacks a sha256, size or artifact: uri naming it")
    return entry


# --- publish -----------------------------------------------------------------

def checked(checks, name, passed, **detail):
    checks.append({"check": name, "passed": bool(passed), **detail})
    if not passed:
        die(f"{name} failed ({json.dumps(detail, sort_keys=True)}); nothing was published")


def publish(root, stage, out, mode):
    root = root.resolve()
    run = stage / ".klt/place-and-route"
    raw, asbuilt = run / f"{TOP}.gds", run / f"{TOP}.v"
    for path in (raw, asbuilt, stage / "netlist.v", stage / "pnr_request.json", stage / "response.json"):
        if not path.is_file():
            die(f"{path} is missing; collect a finished route")
    if not out.is_relative_to(root):
        die(f"{out} is outside the checkout, so the stream has no repo path to be named by")
    rel_out = out.relative_to(root)
    if raw.stat().st_size <= GIT_LIMIT_BYTES:
        die(f"{raw} is within {GIT_LIMIT_BYTES} bytes and stays eligible for Git")
    if out.exists() and any(out.iterdir()):
        die(f"{out} is not empty; a revision is never rewritten")
    response = load(stage / "response.json", "P&R response")
    provenance = response.get("provenance") or {}
    checks = []
    checked(checks, "route_completed",
            response.get("status") == "ok" and response.get("stage_reached") == "route",
            status=response.get("status"), stage_reached=response.get("stage_reached"))

    # The design revision is the commit whose netlist and request were routed.
    commit = git(root, "rev-parse", "--verify", "HEAD")
    netlist_sha, _ = sha256(stage / "netlist.v")
    routed = (provenance.get("input") or {}).get("content_hash")
    checked(checks, "response_names_staged_netlist", routed == f"sha256:{netlist_sha}",
            staged=f"sha256:{netlist_sha}", response=routed)
    checked(checks, "netlist_is_committed",
            committed(root, commit, NETLIST) == (stage / "netlist.v").read_bytes(), path=NETLIST, commit=commit)
    request_blob = committed(root, commit, REQUEST)
    checked(checks, "request_is_committed",
            request_blob is not None and load(stage / "pnr_request.json", "staged request")
            == dict(json.loads(request_blob), netlist="netlist.v"),
            path=REQUEST, commit=commit)
    pdk = provenance.get("pdk") or {}
    deck = provenance.get("deck") or {}
    checked(checks, "pins_recorded",
            all([response.get("engine_version"), provenance.get("klt_version"), pdk.get("name"), pdk.get("version")]),
            engine_version=response.get("engine_version"), klt_version=provenance.get("klt_version"),
            pdk=pdk.get("name"), pdk_version=pdk.get("version"))

    # Built beside OUT, on its filesystem, so that one rename publishes it.
    made = [p for p in (out.parent, *out.parent.parents) if not p.exists()]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{out.name}.collecting.", dir=out.parent))
    try:
        stream = tmp / f"{TOP}.gds"
        shutil.copyfile(raw, stream)
        digest, size = sha256(stream)
        name = (rel_out / stream.name).as_posix()
        # Run from the checkout so --repo defaults to its origin, as for any put.
        put = subprocess.run(
            ["klt", "artifact", "put", str(stream), "--name", name, "--media-type", MEDIA_TYPE,
             "--manifest", str(tmp / MANIFEST), "--commit", commit, "--format", "json"],
            cwd=root, capture_output=True, text=True)
        if put.returncode:
            sys.stderr.write(put.stderr)
            die(f"klt artifact put exited {put.returncode}: the stream is not stored and nothing was published")
        report = json.loads(put.stdout)
        entry = stream_entry(tmp / MANIFEST, name)
        test_store = bool(report.get("test_store"))
        checked(checks, "stream_stored",
                (entry["sha256"], entry["size"], entry.get("media_type")) == (digest, size, MEDIA_TYPE),
                sha256=entry["sha256"], size=entry["size"], uri=entry["uri"], test_store=test_store)

        shutil.copyfile(asbuilt, tmp / f"{TOP}.asbuilt.v")
        shutil.copyfile(stage / "response.json", tmp / "pnr_response.json")
        # The stream stays beside its manifest for the checks that read it, untracked.
        (tmp / ".gitignore").write_text(f"/{stream.name}\n")
        remote = (response.get("environment") or {}).get("remote") or {}
        summary = {
            "schema": SUMMARY_SCHEMA,
            "top": TOP,
            "design": {
                "commit": commit,
                "netlist": {"path": NETLIST, "sha256": netlist_sha},
                "request": {"path": REQUEST, "sha256": hashlib.sha256(request_blob).hexdigest()},
            },
            "stream": {
                "storage": "store",
                "git_limit_bytes": GIT_LIMIT_BYTES,
                "manifest": (rel_out / MANIFEST).as_posix(),
                "name": name,
                "sha256": digest,
                "size": size,
                "uri": entry["uri"],
                "media_type": MEDIA_TYPE,
            },
            "files": {f.name: dict(zip(("sha256", "size"), sha256(f)))
                      for f in (tmp / f"{TOP}.asbuilt.v", tmp / "pnr_response.json")},
            "tools": {
                "engine": response.get("engine"),
                "engine_version": response.get("engine_version"),
                "klt_version": provenance.get("klt_version"),
                "klt_git_commit": provenance.get("klt_git_commit"),
                "klayout_version": provenance.get("klayout_version"),
                "runner_klt_version": remote.get("runner_klt_version"),
                "client_klt_version": remote.get("client_klt_version"),
                "collector_klt_version": entry["producer"]["version"],
            },
            "pdk": {"name": pdk.get("name"), "version": pdk.get("version"),
                    "deck": {"name": deck.get("name"), "content_hash": deck.get("content_hash")}},
            "command": {
                "argv": ["layout/run.sh"] + (["--attach", "STAGE_DIR"] if mode == "attach" else []),
                "env": {"FFT256_PNR_OUT": rel_out.as_posix()},
                "batch_job_id": remote.get("job_id"),
            },
            "checks": checks,
        }
        (tmp / SUMMARY).write_text(json.dumps(summary, indent=2) + "\n")
        # mkdtemp and the manifest writer keep their files private; a checkout does not.
        umask = os.umask(0)
        os.umask(umask)
        tmp.chmod(0o777 & ~umask)
        (tmp / MANIFEST).chmod(0o666 & ~umask)
        # Until here OUT is absent or empty, and a failure leaves it so.
        os.rename(tmp, out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        for path in made:
            try:
                path.rmdir()
            except OSError:
                break
        raise
    if test_store:
        print("warning: stored in a klt test store; this revision is not evidence", file=sys.stderr)
    return summary


# --- selection and regeneration ----------------------------------------------

def selected(root):
    """Describe the stream item 2 of the block manifest selects."""
    root = root.resolve()
    cite = (load(root / BLOCK, "block manifest").get("evidence") or {}).get("2")
    if not isinstance(cite, dict) or "file" not in cite:
        die(f"{BLOCK} cites no item 2 attestation, so no layout is selected")
    attestation = load(inside(root, cite["file"], "item 2 attestation"), "item 2 attestation")
    try:
        bound = attestation["provenance"]["input"]
        path = bound["path"]["path"] if isinstance(bound["path"], dict) else bound["path"]
    except (KeyError, TypeError):
        die(f"{cite['file']} binds no stream (provenance.input.path)")
    inside(root, path, "attested stream")
    info = {"storage": "git", "path": path, "attestation": cite["file"]}
    if "artifact_manifest" not in cite:
        return info

    manifest = inside(root, cite["artifact_manifest"], "artifact_manifest")
    if cite.get("artifact_member", path) != path:
        die(f"artifact_member {cite['artifact_member']} is not the attested stream {path}")
    entry = stream_entry(manifest, path)
    pin = f"sha256:{entry['sha256']}"
    for what, value in (("block manifest pin", cite.get("content_hash")),
                        (f"{cite['file']} content_hash", bound.get("content_hash"))):
        if value != pin:
            die(f"{what} {value} is not the selected entry's {pin}")
    summary_path = manifest.parent / SUMMARY
    summary = load(summary_path, "revision summary")
    stream = summary.get("stream") or {}
    for key in ("name", "sha256", "size", "uri"):
        if stream.get(key) != entry[key]:
            die(f"{summary_path} stream.{key} {stream.get(key)!r} is not the manifest entry's {entry[key]!r}")
    try:
        netlist = summary["design"]["netlist"]
        netlist_path, netlist_sha = netlist["path"], netlist["sha256"]
    except (KeyError, TypeError):
        die(f"{summary_path} records no input netlist")
    info.update(storage="store", manifest=cite["artifact_manifest"],
                summary=summary_path.relative_to(root).as_posix(),
                sha256=entry["sha256"], size=entry["size"], uri=entry["uri"],
                netlist_path=netlist_path, netlist_sha256=netlist_sha)
    return info


def compare(root, regenerated):
    """Exit status of the offline regeneration check of a store-held stream."""
    info = selected(root)
    if info["storage"] != "store":
        die(f"{info['path']} is tracked in Git; layout/verify.sh compares its geometry digest")
    opener = gzip.open if regenerated.name.endswith(".gz") else open
    digest, size = sha256(regenerated, opener)
    print(f"selected entry:     sha256:{info['sha256']}  {info['size']} bytes  {info['path']}")
    print(f"regenerated stream: sha256:{digest}  {size} bytes  {regenerated}")
    if (digest, size) != (info["sha256"], info["size"]):
        print(f"error: the regenerated stream is not byte for byte the entry {info['manifest']} names",
              file=sys.stderr)
        return 1
    print("reproduced: the regenerated stream has the selected entry's SHA-256 and size")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("storage")
    p.add_argument("file", type=Path)
    p = sub.add_parser("publish")
    p.add_argument("stage", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--mode", choices=("direct", "attach"), default="direct")
    p = sub.add_parser("selected")
    p.add_argument("--field")
    p = sub.add_parser("compare")
    p.add_argument("regenerated", type=Path)
    args = ap.parse_args()

    if args.verb == "storage":
        print("store" if args.file.stat().st_size > GIT_LIMIT_BYTES else "git")
    elif args.verb == "publish":
        summary = publish(ROOT, args.stage.resolve(), args.out.resolve(), args.mode)
        print(f"manifest: {summary['stream']['manifest']}")
        print(f"stream: {summary['stream']['name']} sha256:{summary['stream']['sha256']} "
              f"({summary['stream']['size']} bytes, held in the artifact store, ignored by Git)")
    elif args.verb == "selected":
        info = selected(ROOT)
        if args.field is None:
            print(json.dumps(info, indent=2))
        elif args.field not in info:
            die(f"the selected stream has no {args.field}")
        else:
            print(info[args.field])
    else:
        sys.exit(compare(ROOT, args.regenerated))


if __name__ == "__main__":
    main()
