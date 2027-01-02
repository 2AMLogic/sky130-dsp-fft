#!/usr/bin/env python3
"""Layout revisions: how a finished route is collected, and which routed stream
the record selects (issue #371). See layout/README.md, "Streams over 5 MB".

    layout/revision.py available OUT           refuse an OUT that holds a run, on
                                               disk or in Git
    layout/revision.py collect STAGE_DIR OUT   write OUT from STAGE_DIR's route in
                                               one rename; a revision's stream over
                                               the Git limit is stored first
    layout/revision.py selected [--field F]    the stream item 2 of the block
                                               manifest selects
    layout/revision.py routed RUN_DIR SHA256   refuse a collected run whose response
                                               names another input netlist
    layout/revision.py compare REGENERATED     regenerated stream (.gds or .gds.gz)
                                               against the selected store entry

All but `routed` need `git`. Only a `collect` that stores a stream needs `klt`
and a broker (KLT_ARTIFACT_BROKER); the rest read the checkout alone and contact
nothing. Standard library only.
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


# --- collection --------------------------------------------------------------

def require_available(root, out):
    """Refuse an OUT that holds a run: on disk, in the index or in HEAD.

    A sparse checkout leaves committed revisions off the disk, so an absent
    directory does not say that its name is free.
    """
    held = None
    if out.exists() and not (out.is_dir() and not any(out.iterdir())):
        held = "already holds a run"
    elif out.is_relative_to(root):
        # --with-tree adds what HEAD holds to what the index does.
        if git(root, "--literal-pathspecs", "ls-files", "--with-tree=HEAD", "--",
               out.relative_to(root).as_posix()):
            held = "already holds a run in Git, though not on disk"
    if held:
        die(f"{out} {held}, which is kept; collect a new revision into its own directory with FFT256_PNR_OUT")


def checked(checks, name, passed, otherwise="nothing was published", **detail):
    checks.append({"check": name, "passed": bool(passed), **detail})
    if not passed:
        die(f"{name} failed ({json.dumps(detail, sort_keys=True)}); {otherwise}")


def check_route(checks, response, netlist_sha, otherwise="nothing was published"):
    """The response is of a completed route of the netlist with NETLIST_SHA.

    A batch job routes the netlist it was submitted with. Only its response says
    which that was: the stage's netlist.v can have been replaced since.
    """
    checked(checks, "route_completed",
            response.get("status") == "ok" and response.get("stage_reached") == "route",
            otherwise, status=response.get("status"), stage_reached=response.get("stage_reached"))
    routed = ((response.get("provenance") or {}).get("input") or {}).get("content_hash")
    checked(checks, "response_names_staged_netlist", routed == f"sha256:{netlist_sha}",
            otherwise, staged=f"sha256:{netlist_sha}", response=routed)


def collect(root, stage, out, mode, scratch):
    """Write OUT from STAGE's finished route; return the summary of a stored revision.

    Only a route of the committed netlist collected inside the checkout can
    become a committed revision, so only there is the response checked and does
    the stream's size decide where it is held. Trials and scratch runs are
    compared, not committed.
    """
    root = root.resolve()
    require_available(root, out)
    run = stage / ".klt/place-and-route"
    raw, asbuilt = run / f"{TOP}.gds", run / f"{TOP}.v"
    for path in (raw, asbuilt, stage / "netlist.v", stage / "pnr_request.json", stage / "response.json"):
        if not path.is_file():
            die(f"{path} is missing; collect a finished route")
    revision = not scratch and out.is_relative_to(root)
    response = load(stage / "response.json", "P&R response")
    checks, summary = [], None
    if revision:
        check_route(checks, response, sha256(stage / "netlist.v")[0])

    # Built beside OUT, on its filesystem, so that one rename publishes it.
    made = [p for p in (out.parent, *out.parent.parents) if not p.exists()]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{out.name}.collecting.", dir=out.parent))
    try:
        shutil.copyfile(asbuilt, tmp / f"{TOP}.asbuilt.v")
        shutil.copyfile(stage / "response.json", tmp / "pnr_response.json")
        if revision and raw.stat().st_size > GIT_LIMIT_BYTES:
            summary = store(root, stage, raw, tmp, out.relative_to(root), mode, response, checks)
        else:
            # gzip without a name or timestamp in the header, so the container
            # is as reproducible as the stream; KLayout and klt read it directly.
            with open(raw, "rb") as src, open(tmp / f"{TOP}.gds.gz", "wb") as dst:
                subprocess.run(["gzip", "-n"], stdin=src, stdout=dst, check=True)
        # mkdtemp keeps its directory private; a checkout does not.
        umask = os.umask(0)
        os.umask(umask)
        tmp.chmod(0o777 & ~umask)
        # Until here OUT is absent or empty, and a failure leaves it so. The
        # rename fails if another collection has filled OUT in the meantime.
        try:
            os.rename(tmp, out)
        except OSError as e:
            die(f"cannot publish {out}: {e.strerror}; whatever it holds is left as it is")
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        for path in made:
            try:
                path.rmdir()
            except OSError:
                break
        raise
    if revision and (out / f"{TOP}.asbuilt.v").stat().st_size > GIT_LIMIT_BYTES:
        print(f"note: {out / TOP}.asbuilt.v is also over the 5 MB limit as produced; "
              "this collector stores the stream only (issue #371)", file=sys.stderr)
    return summary


def store(root, stage, raw, tmp, rel_out, mode, response, checks):
    """Upload the stream RAW and write its manifest, summary and local copy into TMP."""
    provenance = response["provenance"]
    # The design revision is the commit whose netlist and request were routed.
    commit = git(root, "rev-parse", "--verify", "HEAD")
    netlist_sha, _ = sha256(stage / "netlist.v")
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
    # The manifest writer keeps its file private; a checkout does not.
    (tmp / MANIFEST).chmod((tmp / SUMMARY).stat().st_mode & 0o777)
    if test_store:
        print("warning: stored in a klt test store; this revision is not evidence", file=sys.stderr)
    return summary


# --- selection and regeneration ----------------------------------------------

def selected(root):
    """Describe the stream item 2 of the block manifest selects.

    The weaker, geometry comparison is only for a stream Git itself holds. An
    item 2 entry without `artifact_manifest` is not enough to say so: a stored
    revision leaves an ignored copy of its stream at the attested path.
    """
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
    stream_path = inside(root, path, "attested stream")
    info = {"storage": "git", "path": path, "attestation": cite["file"]}
    pins = (("block manifest pin", cite.get("content_hash")),
            (f"{cite['file']} content_hash", bound.get("content_hash")))
    if "artifact_manifest" not in cite:
        blob = committed(root, "HEAD", path)
        if blob is None:
            die(f"{path} is not committed in Git, and item 2 of {BLOCK} names no artifact_manifest that holds it")
        if not stream_path.is_file():
            die(f"{stream_path} is missing")
        info["sha256"] = hashlib.sha256(blob).hexdigest()
        for what, value in (*pins, (path, f"sha256:{sha256(stream_path)[0]}")):
            if value != f"sha256:{info['sha256']}":
                die(f"{what} {value} is not the committed stream's sha256:{info['sha256']}")
        return info

    manifest = inside(root, cite["artifact_manifest"], "artifact_manifest")
    if cite.get("artifact_member", path) != path:
        die(f"artifact_member {cite['artifact_member']} is not the attested stream {path}")
    entry = stream_entry(manifest, path)
    pin = f"sha256:{entry['sha256']}"
    for what, value in pins:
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
    p = sub.add_parser("available")
    p.add_argument("out", type=Path)
    p = sub.add_parser("collect")
    p.add_argument("stage", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--mode", choices=("direct", "attach"), default="direct")
    p.add_argument("--scratch", action="store_true", help="a trial or a rerun: never a revision, never stored")
    p = sub.add_parser("selected")
    p.add_argument("--field")
    p = sub.add_parser("routed")
    p.add_argument("run", type=Path)
    p.add_argument("netlist_sha256")
    p = sub.add_parser("compare")
    p.add_argument("regenerated", type=Path)
    args = ap.parse_args()

    if args.verb == "available":
        require_available(ROOT, args.out.resolve())
    elif args.verb == "collect":
        out = args.out.resolve()
        summary = collect(ROOT, args.stage.resolve(), out, args.mode, args.scratch)
        if summary:
            print(f"manifest: {summary['stream']['manifest']}")
            print(f"stream: {summary['stream']['name']} sha256:{summary['stream']['sha256']} "
                  f"({summary['stream']['size']} bytes)")
            print(f"gds: {out / TOP}.gds (held in the artifact store and ignored by Git)")
        else:
            print(f"gds: {out / TOP}.gds.gz")
        print(f"netlist: {out / TOP}.asbuilt.v")
        print(f"response: {out / 'pnr_response.json'}")
    elif args.verb == "selected":
        info = selected(ROOT)
        if args.field is None:
            print(json.dumps(info, indent=2))
        elif args.field not in info:
            die(f"the selected stream has no {args.field}")
        else:
            print(info[args.field])
    elif args.verb == "routed":
        check_route([], load(args.run / "pnr_response.json", "P&R response"), args.netlist_sha256,
                    otherwise="the rerun says nothing about the selected stream")
    else:
        sys.exit(compare(ROOT, args.regenerated))


if __name__ == "__main__":
    main()
