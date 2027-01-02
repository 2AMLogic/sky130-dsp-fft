#!/usr/bin/env python3
"""Layout revisions: how a finished route is collected, and which routed stream
the record selects (issue #371). See layout/README.md, "Streams over 5 MB".

    layout/revision.py available KIND OUT      refuse an OUT that a revision, trial
                                               or scratch collection may not write
    layout/revision.py kind STAGE_DIR          which of those STAGE_DIR was submitted
                                               for; empty when it does not say
    layout/revision.py set-aside STAGE_DIR     move what an earlier attach installed
                                               to STAGE_DIR/.klt/previous
    layout/revision.py collect STAGE_DIR OUT   write OUT from STAGE_DIR's route in
                                               one rename, as what STAGE_DIR was
                                               submitted for; a revision's stream
                                               over the Git limit is stored first
    layout/revision.py selected                the stream item 2 of the block
                                               manifest selects and the netlist it
                                               was routed from, as JSON
    layout/revision.py field SELECTION F       one field of SELECTION, the JSON that
                                               `selected` printed
    layout/revision.py fetch SELECTION         put SELECTION's stream at its path in
                                               the checkout; one the store holds is
                                               downloaded and verified with `klt
                                               artifact get`
    layout/revision.py request TEMPLATE SELECTION [--url URL]
                                               the klt request that runs TEMPLATE on
                                               SELECTION's stream, or on the public
                                               copy of it at URL; print its path
    layout/revision.py bound REPORT SELECTION  refuse a klt report that did not read
                                               SELECTION's stream (and, for LVS, its
                                               as-built netlist)
    layout/revision.py custody                 refuse a stored selection without
                                               committed evidence that the store
                                               held its bytes; contacts nothing
    layout/revision.py preflight [STAGE_DIR]   same, checking the input and any
                                               submitted verification selection
    layout/revision.py compare SELECTION RUN   the rerun collected in RUN against
                                               SELECTION, the JSON `preflight`
                                               printed before the rerun

`fetch`, `request` and `bound` refuse a SELECTION that the record no longer
makes, so a replay reads the record once and every step is of that stream.

All need `git`. A `collect` that stores a stream needs `klt` and a broker
(KLT_ARTIFACT_BROKER), and a `compare` with a stream tracked in Git needs `klt
stats`. A `fetch` of a stored stream needs `klt` and the broker too. The rest
read the checkout alone; only that `collect` and that `fetch` contact a store.
`set-aside` and `collect` hold the stage's lock, the one layout/run.sh takes.
Standard library only.
"""

import argparse
import fcntl
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
TOP = "fft256_stream"
# Fleet rule of 2027-01-01: a generated file larger than this as produced,
# before any compression, is held in the artifact store and not in Git.
GIT_LIMIT_BYTES = 5_000_000
# The route that predates the rule. Its requests and reports have their own places
# in layout, lvs and erc; those of any other route go beside its stream.
HISTORICAL = f"layout/out/{TOP}.gds.gz"
BLOCK = "manifests/sky130-dsp-fft.json"
NETLIST = f"netlist/{TOP}.sky130_fd_sc_hd.v"
REQUEST = "layout/pnr_request.json"
MANIFEST = "artifacts.manifest.json"
SUMMARY = "summary.json"
MEDIA_TYPE = "application/x-gdsii"
RUN_DIR = ".klt/place-and-route"  # where klt installs a job's files in its stage
PREVIOUS = ".klt/previous"  # where the files of the attach before go
KINDS = ("revision", "trial", "scratch")
SUMMARY_SCHEMA = "fft256.layout_revision/1"


def die(msg, code=1):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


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


def parse(blob, what):
    """The JSON object in BLOB, bytes already read from a stage."""
    try:
        doc = json.loads(blob)
    except ValueError as e:
        die(f"cannot read {what}: {e}")
    if not isinstance(doc, dict):
        die(f"{what} is not a JSON object")
    return doc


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


def record(root, commit, rel, what):
    """The JSON object COMMIT holds at REL.

    The working copy must hold the same bytes: an edit that is not committed
    neither counts as the record nor is passed over in silence.
    """
    path = inside(root, rel, what)
    blob = committed(root, commit, rel)
    if blob is None:
        die(f"{what} {rel} is not committed in Git")
    if not path.is_file() or path.read_bytes() != blob:
        die(f"{what} {rel} is not as HEAD holds it; commit or restore it")
    try:
        doc = json.loads(blob)
    except ValueError as e:
        die(f"cannot read {what} {rel}: {e}")
    if not isinstance(doc, dict):
        die(f"{what} {rel} is not a JSON object")
    return doc


def stream_entry(manifest, manifest_path, name):
    """The one MANIFEST entry named NAME. A second is refused even if it agrees in
    part: which of them counts would depend on their order."""
    entries = manifest.get("entries") if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        die(f"{manifest_path} has no entries")
    found = [e for e in entries if isinstance(e, dict) and e.get("name") == name]
    if len(found) != 1:
        die(f"{manifest_path} names {name} {'more than once' if found else 'nowhere'}")
    entry = found[0]
    digest, size, uri = entry.get("sha256"), entry.get("size"), entry.get("uri")
    if not (isinstance(digest, str) and len(digest) == 64 and isinstance(size, int)
            and isinstance(uri, str) and uri.startswith("artifact:") and uri.endswith(digest)):
        die(f"{manifest_path} entry {name} lacks a sha256, size or artifact: uri naming it")
    return entry


# --- collection --------------------------------------------------------------

def checkout_of(path):
    """The root of the Git checkout PATH is or would be in, or None."""
    while not path.is_dir():
        path = path.parent
    run = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return None if run.returncode else Path(run.stdout.rstrip("\n")).resolve()


def in_kept(root, path):
    """Whether PATH, resolved, is where revisions are kept: layout/out and
    layout/revisions of the checkout ROOT, or of the one PATH is in."""
    return any(path.is_relative_to((top / "layout" / name).resolve())
               for top in {root, checkout_of(path) or root} for name in ("out", "revisions"))


def require_destination(root, kind, out):
    """Refuse an OUT that a collection of KIND may not write, before anything is written.

    A revision goes to layout/out or below layout/revisions of this checkout and
    nothing else does, so whatever protects those two protects every revision.

    No collection writes into a run, or inside one: on disk, in the index or in
    HEAD. A sparse checkout leaves committed revisions off the disk, so an
    absent directory does not say that its name is free.
    """
    if ".klt" in out.parts:
        die(f"{out} is inside a .klt directory, whose contents klt and set-aside replace; set another FFT256_PNR_OUT", 2)
    if kind != "revision" and in_kept(root, out):
        die("set FFT256_PNR_OUT outside layout/out and layout/revisions for a trial or scratch run", 2)
    held = None
    top = checkout_of(out)
    if out.exists() and not (out.is_dir() and not any(out.iterdir())):
        held = "already holds a run"
    elif top and out != top:
        # --with-tree adds what HEAD holds to what the index does.
        if git(top, "--literal-pathspecs", "ls-files", "--with-tree=HEAD", "--", out.relative_to(top).as_posix()):
            held = "already holds a run in Git, though not on disk"
        else:
            # Every collected run has a response, whichever form its stream took.
            responses = [p / "pnr_response.json" for p in out.parents if p.is_relative_to(top)]
            if any(p.exists() for p in responses) or git(
                    top, "--literal-pathspecs", "ls-files", "--with-tree=HEAD", "--",
                    *(p.relative_to(top).as_posix() for p in responses)):
                held = "is inside the directory of another run"
    if held:
        die(f"{out} {held}, which is kept; collect a new revision into its own directory with FFT256_PNR_OUT")
    if kind == "revision" and not (out == root / "layout/out" or root / "layout/revisions" in out.parents):
        die(f"{out} is not a place for a revision of {root}; set FFT256_PNR_OUT=layout/revisions/NAME, "
            "or submit with FFT256_PNR_SCRATCH=1 to collect a copy that is not one", 2)


def saved_kind(stage):
    """What STAGE was submitted for, or None when it does not say.

    A stage that says more than one thing is not a revision if any of them is not.
    """
    if (stage / "trial-output").is_file():
        return "trial"
    # A verification whose destination is missing is still not a revision.
    if (stage / "scratch-output").is_file() or (stage / "verification.json").is_file():
        return "scratch"
    return "revision" if (stage / "revision-output").is_file() else None


def settled_kind(stage, asked):
    """The kind STAGE is collected as: the saved one, which ASKED cannot change."""
    saved = saved_kind(stage)
    if saved is None and asked is None:
        die(f"{stage} does not say how it was submitted; collect it with layout/run.sh --attach", 2)
    if saved and asked and asked != saved:
        die(f"{stage} was submitted as a {saved} run and cannot be collected as a {asked} run", 2)
    return saved or asked


def lock_stage(stage, fd):
    """Hold STAGE's lock until this process exits, or refuse a stage in use.

    Every attach rewrites the files a collection reads. FD is the descriptor on
    which layout/run.sh already holds the lock: locking it again succeeds, and
    takes the lock if the caller did not have it.
    """
    try:
        if fd is None:
            fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY)
        elif not os.path.samestat(os.fstat(fd), os.stat(stage)):
            die(f"descriptor {fd} is not {stage}", 2)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        die(f"cannot lock {stage}: {e.strerror}; retry when the other submission, attachment or collection finishes")


def set_aside(stage):
    """Leave only the submission in STAGE's run directory; the rest goes to PREVIOUS.

    Everything moves, not just the stream: postroute/trial.py reads the DEF.
    PREVIOUS is under .klt, which Git ignores and no collection may write to, so
    what is deleted here is only ever an earlier set.
    """
    run, previous = stage / RUN_DIR, stage / PREVIOUS
    installed = [p for p in run.iterdir() if p.name != "par-submit.json"]
    if not installed:
        return
    if previous.exists():
        shutil.rmtree(previous)
    previous.mkdir()
    for path in installed:
        path.rename(previous / path.name)


def checked(checks, name, passed, otherwise="nothing was published", **detail):
    checks.append({"check": name, "passed": bool(passed), **detail})
    if not passed:
        die(f"{name} failed ({json.dumps(detail, sort_keys=True)}); {otherwise}")


def routed_input(response):
    """The content hash of the netlist a P&R response says was routed, if it does."""
    return ((response.get("provenance") or {}).get("input") or {}).get("content_hash")


def check_route(checks, response, netlist_sha, otherwise="nothing was published"):
    """The response is of a completed route of the netlist with NETLIST_SHA.

    A batch job routes the netlist it was submitted with. Only its response says
    which that was: the stage's netlist.v can have been replaced since.
    """
    checked(checks, "route_completed",
            response.get("status") == "ok" and response.get("stage_reached") == "route",
            otherwise, status=response.get("status"), stage_reached=response.get("stage_reached"))
    routed = routed_input(response)
    checked(checks, "response_names_staged_netlist", routed == f"sha256:{netlist_sha}",
            otherwise, staged=f"sha256:{netlist_sha}", response=routed)


def collect(root, stage, out, mode, asked):
    """Write OUT from STAGE's finished route; return the summary of a stored revision.

    The kind saved in the stage decides what is checked, whoever calls; ASKED is
    for a stage that saved none. Only of a revision is the response checked and
    does the stream's size decide where it is held. Trials and scratch runs are
    compared, not committed. One whose files are over the limit leaves a
    .gitignore for them, since OUT may be in this checkout or another.

    The caller holds the stage's lock. The stream is measured, and then stored or
    compressed, from one private copy.

    The stage's input, request and response are read once, and the commit is
    named once, so the checks and the summary describe one route.
    """
    root = root.resolve()
    kind = settled_kind(stage, asked)
    require_destination(root, kind, out)
    run = stage / RUN_DIR
    raw, asbuilt = run / f"{TOP}.gds", run / f"{TOP}.v"
    for path in (raw, asbuilt, stage / "netlist.v", stage / "pnr_request.json", stage / "response.json"):
        if not path.is_file():
            die(f"{path} is missing; collect a finished route")
    revision = kind == "revision"
    response_blob = (stage / "response.json").read_bytes()
    response = parse(response_blob, f"P&R response {stage / 'response.json'}")
    checks, design, summary = [], None, None
    if revision:
        netlist = (stage / "netlist.v").read_bytes()
        netlist_sha = hashlib.sha256(netlist).hexdigest()
        check_route(checks, response, netlist_sha)
        design = check_design(checks, root, netlist, netlist_sha, (stage / "pnr_request.json").read_bytes())

    # Built beside OUT, on its filesystem, so that one rename publishes it.
    made = [p for p in (out.parent, *out.parent.parents) if not p.exists()]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{out.name}.collecting.", dir=out.parent))
    try:
        shutil.copyfile(asbuilt, tmp / f"{TOP}.asbuilt.v")
        (tmp / "pnr_response.json").write_bytes(response_blob)
        stream = tmp / f"{TOP}.gds"
        shutil.copyfile(raw, stream)
        oversized = stream.stat().st_size > GIT_LIMIT_BYTES
        if revision and oversized:
            summary = store(root, design, stream, tmp, out.relative_to(root), mode, response, checks)
        else:
            # gzip without a name or timestamp in the header, so the container
            # is as reproducible as the stream; KLayout and klt read it directly.
            with open(stream, "rb") as src, open(tmp / f"{TOP}.gds.gz", "wb") as dst:
                subprocess.run(["gzip", "-n"], stdin=src, stdout=dst, check=True)
            stream.unlink()
            if not revision:
                ignored = [f"{TOP}.gds.gz"] if oversized else []
                if (tmp / f"{TOP}.asbuilt.v").stat().st_size > GIT_LIMIT_BYTES:
                    ignored.append(f"{TOP}.asbuilt.v")
                if ignored:
                    ignore(tmp, *ignored)
        # mkdtemp keeps its directory private; a checkout does not.
        umask = os.umask(0)
        os.umask(umask)
        tmp.chmod(0o777 & ~umask)
        # The upload can take long enough for HEAD or the index to take OUT's
        # name, which a sparse checkout does not show on disk.
        require_destination(root, kind, out)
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


def ignore(directory, *names):
    """Keep NAMES in DIRECTORY out of Git, whatever commit is checked out later.

    The rule covers its own file too. Once committed, it would go with the first
    switch to a commit without it and leave the files it covered to `git add`.
    """
    (directory / ".gitignore").write_text("".join(f"/{name}\n" for name in (".gitignore", *names)))


def check_design(checks, root, netlist, netlist_sha, request):
    """The design revision: the commit whose netlist and request were routed.

    NETLIST and REQUEST are the staged bytes, NETLIST_SHA the hash the response
    was checked against.
    """
    commit = git(root, "rev-parse", "--verify", "HEAD")
    checked(checks, "netlist_is_committed", committed(root, commit, NETLIST) == netlist, path=NETLIST, commit=commit)
    request_blob = committed(root, commit, REQUEST)
    checked(checks, "request_is_committed",
            request_blob is not None and parse(request, "staged request")
            == dict(json.loads(request_blob), netlist="netlist.v"),
            path=REQUEST, commit=commit)
    return {
        "commit": commit,
        "netlist": {"path": NETLIST, "sha256": netlist_sha},
        "request": {"path": REQUEST, "sha256": hashlib.sha256(request_blob).hexdigest()},
    }


def store(root, design, stream, tmp, rel_out, mode, response, checks):
    """Upload STREAM, a file in TMP, and write its manifest and summary beside it."""
    provenance = response["provenance"]
    pdk = provenance.get("pdk") or {}
    deck = provenance.get("deck") or {}
    checked(checks, "pins_recorded",
            all([response.get("engine_version"), provenance.get("klt_version"), pdk.get("name"), pdk.get("version")]),
            engine_version=response.get("engine_version"), klt_version=provenance.get("klt_version"),
            pdk=pdk.get("name"), pdk_version=pdk.get("version"))

    digest, size = sha256(stream)
    name = (rel_out / stream.name).as_posix()
    # Run from the checkout so --repo defaults to its origin, as for any put.
    put = subprocess.run(
        ["klt", "artifact", "put", str(stream), "--name", name, "--media-type", MEDIA_TYPE,
         "--manifest", str(tmp / MANIFEST), "--commit", design["commit"], "--format", "json"],
        cwd=root, capture_output=True, text=True)
    if put.returncode:
        sys.stderr.write(put.stderr)
        die(f"klt artifact put exited {put.returncode}: the stream is not stored and nothing was published")
    report = json.loads(put.stdout)
    entry = stream_entry(load(tmp / MANIFEST, "artifact manifest"), tmp / MANIFEST, name)
    test_store = bool(report.get("test_store"))
    checked(checks, "stream_stored",
            (entry["sha256"], entry["size"], entry.get("media_type")) == (digest, size, MEDIA_TYPE),
            sha256=entry["sha256"], size=entry["size"], uri=entry["uri"], test_store=test_store)

    # The stream stays beside its manifest for the checks that read it, untracked.
    ignore(tmp, stream.name)
    remote = (response.get("environment") or {}).get("remote") or {}
    summary = {
        "schema": SUMMARY_SCHEMA,
        "top": TOP,
        "design": design,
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

def recorded_input(root, commit, beside):
    """What the stream at BESIDE was routed from, as the P&R response committed
    in the same directory says: that response's path and the netlist's SHA-256."""
    path = (PurePosixPath(beside).parent / "pnr_response.json").as_posix()
    routed = routed_input(record(root, commit, path, "P&R response"))
    if not (isinstance(routed, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", routed)):
        die(f"{path} names no input netlist (provenance.input.content_hash)")
    return path, routed.removeprefix("sha256:")


def selected(root):
    """Describe the stream item 2 of the block manifest selects.

    Everything is read from one commit, so the stream, its digest and the
    netlist it was routed from belong to one selection.

    The weaker, geometry comparison is only for a stream Git itself holds. An
    item 2 entry without `artifact_manifest` is not enough to say so: a stored
    revision leaves an ignored copy of its stream at the attested path.
    """
    root = root.resolve()
    commit = git(root, "rev-parse", "--verify", "HEAD")
    cite = (record(root, commit, BLOCK, "block manifest").get("evidence") or {}).get("2")
    if not isinstance(cite, dict) or "file" not in cite:
        die(f"{BLOCK} cites no item 2 attestation, so no layout is selected")
    attestation = record(root, commit, cite["file"], "item 2 attestation")
    try:
        bound = attestation["provenance"]["input"]
        path = bound["path"]["path"] if isinstance(bound["path"], dict) else bound["path"]
    except (KeyError, TypeError):
        die(f"{cite['file']} binds no stream (provenance.input.path)")
    stream_path = inside(root, path, "attested stream")
    info = {"commit": commit, "storage": "git", "path": path, "attestation": cite["file"]}
    pins = (("block manifest pin", cite.get("content_hash")),
            (f"{cite['file']} content_hash", bound.get("content_hash")))
    if "artifact_manifest" not in cite:
        blob = committed(root, commit, path)
        if blob is None:
            die(f"{path} is not committed in Git, and item 2 of {BLOCK} names no artifact_manifest that holds it")
        if not stream_path.is_file():
            die(f"{stream_path} is missing")
        info["sha256"] = hashlib.sha256(blob).hexdigest()
        for what, value in (*pins, (path, f"sha256:{sha256(stream_path)[0]}")):
            if value != f"sha256:{info['sha256']}":
                die(f"{what} {value} is not the committed stream's sha256:{info['sha256']}")
        response_path, netlist_sha = recorded_input(root, commit, path)
        info.update(response=response_path, netlist_sha256=netlist_sha)
        return info

    manifest_path = cite["artifact_manifest"]
    manifest = record(root, commit, manifest_path, "artifact manifest")
    if cite.get("artifact_member", path) != path:
        die(f"artifact_member {cite['artifact_member']} is not the attested stream {path}")
    entry = stream_entry(manifest, manifest_path, path)
    pin = f"sha256:{entry['sha256']}"
    for what, value in pins:
        if value != pin:
            die(f"{what} {value} is not the selected entry's {pin}")
    summary_path = (PurePosixPath(manifest_path).parent / SUMMARY).as_posix()
    summary = record(root, commit, summary_path, "revision summary")
    stream = summary.get("stream") or {}
    for key in ("name", "sha256", "size", "uri"):
        if stream.get(key) != entry[key]:
            die(f"{summary_path} stream.{key} {stream.get(key)!r} is not the manifest entry's {entry[key]!r}")
    try:
        netlist_sha = summary["design"]["netlist"]["sha256"]
    except (KeyError, TypeError):
        die(f"{summary_path} records no input netlist")
    response_path, routed_sha = recorded_input(root, commit, manifest_path)
    if netlist_sha != routed_sha:
        die(f"{summary_path} design.netlist.sha256 {netlist_sha} is not the input {response_path} "
            f"says was routed, {routed_sha}")
    info.update(storage="store", manifest=manifest_path, summary=summary_path, response=response_path,
                sha256=entry["sha256"], size=entry["size"], uri=entry["uri"], netlist_sha256=netlist_sha)
    return info


# --- replay and custody ------------------------------------------------------

def fetch(root, selection=None):
    """Put the stream of SELECTION (default: the current one) at its path in the
    checkout; return the selection.

    `selected` has already compared a stream Git holds with HEAD. One the store
    holds is downloaded every time: a copy left by an earlier run says nothing
    about the store. It replaces that copy only once it is verified, and no other
    stream stands in for one that cannot be had.
    """
    root = root.resolve()
    info = selected(root)
    if selection is not None:
        require_same_selection(selection, info)
    if info["storage"] != "store":
        return info
    if git(root, "--literal-pathspecs", "ls-files", "--with-tree=HEAD", "--", info["path"]):
        die(f"{info['path']} is held by the store and tracked in Git too; remove it from Git")
    # Through a link the download would replace a file the check above did not see.
    path = root / info["path"]
    if path.resolve() != path:
        die(f"{info['path']} is redirected to {path.resolve()} by a symbolic link; remove the link")
    path.parent.mkdir(parents=True, exist_ok=True)
    # The name is one .gitignore covers, should a killed run leave it behind.
    with tempfile.TemporaryDirectory(prefix=f".{path.name}.collecting.", dir=path.parent) as tmp:
        copy = Path(tmp) / path.name
        got = subprocess.run(
            ["klt", "artifact", "get", f"{info['manifest']}#{info['path']}", "-o", str(copy), "--format", "json"],
            cwd=root, capture_output=True, text=True)
        if got.returncode:
            sys.stderr.write(got.stderr or got.stdout)
            die(f"klt artifact get exited {got.returncode}: {info['path']} was not fetched, and no other stream "
                "is used in its place")
        if not copy.is_file() or sha256(copy) != (info["sha256"], info["size"]):
            die(f"klt artifact get did not deliver the bytes {info['manifest']} names for {info['path']}")
        umask = os.umask(0)
        os.umask(umask)
        copy.chmod(0o666 & ~umask)
        # The download can take long enough for the record to select another stream.
        require_same_selection(info, selected(root))
        os.replace(copy, path)
    if parse(got.stdout, "klt artifact get report").get("test_store"):
        print("warning: fetched from a klt test store; a result on this stream is not evidence", file=sys.stderr)
    return info


# The fields of a klt request that name an input, relative to the request's directory.
REQUEST_PATHS = (("file",), ("expect_rule_categories_file",), ("negative_control",),
                 ("layout", "file"), ("reference", "netlist"))


def request(root, template, selection, url=None):
    """The request that runs TEMPLATE on SELECTION's stream, as a repo-relative path.

    TEMPLATE is written for the historical route and is used as it is for that
    one. For any other the request is written beside the stream, with every
    input named from there, and can be committed with the report it produces.

    With URL the batch runner downloads the stream itself. It is pinned to the raw
    SHA-256 of the selection, so URL must serve the uncompressed stream.
    """
    root = root.resolve()
    require_same_selection(selection, selected(root))
    stream = PurePosixPath(selection["path"])
    source = inside(root, template, "request template")
    if url and selection["storage"] != "store":
        die(f"{stream} is in Git and is uploaded from there; a URL is for a stream the store holds")
    if selection["path"] == HISTORICAL:
        return template
    here = root / stream.parent
    moved = {root / HISTORICAL: root / stream,
             root / f"layout/out/{TOP}.asbuilt.v": here / f"{TOP}.asbuilt.v"}
    doc = load(source, "request template")
    for *parents, key in REQUEST_PATHS:
        at = doc
        for parent in parents:
            at = at.get(parent) or {}
        if key in at:
            path = Path(os.path.normpath(source.parent / at[key]))
            at[key] = Path(os.path.relpath(moved.get(path, path), here)).as_posix()
    if url:
        doc.update(file=url, expect_input_hash=f"sha256:{selection['sha256']}")
    out = here / source.name
    # Renamed into place: a link at that name is replaced and not written through.
    with tempfile.TemporaryDirectory(prefix=f".{out.name}.collecting.", dir=here) as tmp:
        (Path(tmp) / out.name).write_text(json.dumps(doc, indent=2) + "\n")
        os.replace(Path(tmp) / out.name, out)
    return out.relative_to(root).as_posix()


def bound(root, path, selection):
    """Refuse the klt report at PATH unless it is of SELECTION's stream, which the
    record must still select. An LVS report must name the as-built netlist beside
    that stream too."""
    root = root.resolve()
    require_same_selection(selection, selected(root))
    try:
        with (gzip.open if str(path).endswith(".gz") else open)(path, "rb") as f:
            report = parse(f.read(), f"report {path}")
    except (OSError, EOFError) as e:
        die(f"cannot read report {path}: {e}")
    provenance, environment = report.get("provenance") or {}, report.get("environment") or {}
    read = {"stream": ((provenance.get("input") or {}).get("content_hash"), selection["sha256"])}
    if "reference" in report:
        asbuilt = root / PurePosixPath(selection["path"]).parent / f"{TOP}.asbuilt.v"
        if not asbuilt.is_file():
            die(f"{asbuilt} is missing")
        read["layout"] = (environment.get("layout_sha256"), selection["sha256"])
        read["reference netlist"] = (environment.get("reference_sha256"), sha256(asbuilt)[0])
    for what, (got, want) in read.items():
        if str(got).removeprefix("sha256:") != want:
            die(f"{path} read the {what} {got} and not the sha256:{want} of {selection['path']}'s route")


def is_count(value, expected):
    """Whether VALUE is the JSON integer EXPECTED; `true` is not 1."""
    return type(value) is int and value == expected


def passed_attestation(attestation, path, digest):
    """Whether ATTESTATION is the complete, passing `klt signoff --attest 2` of the
    stream at PATH: its three stream checks in order, then any inventory commands."""
    made = attestation.get("attestation")
    checks = made.get("checks") if isinstance(made, dict) else None
    if not isinstance(checks, list) or not all(isinstance(c, dict) and c.get("passed") is True for c in checks):
        return False
    stream, commands = checks[:3], checks[3:]
    if ([c.get("check") for c in stream] != ["stream_readable", "top_cell_non_empty", "dbu_on_grid"]
            or any(c.get("role") != "layout" or "path" in c for c in stream)
            or any(c.get("check") != "command" or c.get("role") != "audit" or "error" in c
                   or not is_count(c.get("exit_status"), 0) for c in commands)):
        return False
    tops, dbu = stream[1].get("top_cells"), stream[2].get("dbu")
    return (attestation.get("status") == "pass" and is_count(attestation.get("t1_item"), 2)
            and attestation.get("source") == path
            and made.get("producer") == "klt signoff --attest" and made.get("hash_algorithm") == "sha256-raw-bytes"
            and all(is_count(made.get(k), len(checks)) for k in ("check_count", "passed_count"))
            and stream[0].get("content_hash") == f"sha256:{digest}"
            and isinstance(tops, list) and bool(tops) and all(isinstance(t, str) for t in tops)
            and type(dbu) in (int, float) and math.isfinite(dbu) and dbu > 0
            and math.isclose(1 / dbu, round(1 / dbu), rel_tol=1e-6))


def consistent_verification(report):
    """Whether REPORT is a finished `klt artifact verify` whose status and counts
    follow from its rows. Rows of other entries may have failed."""
    rows = report.get("entries")
    if "error" in report or "root" in report or not is_count(report.get("schema_version"), 1) or not (
            isinstance(rows, list) and all(
                isinstance(r, dict) and "name" in r and "path" not in r
                and r.get("status") in ("ok", "missing", "hash_mismatch", "size_mismatch", "key_mismatch")
                and type(r.get("size")) is int and r["size"] > 0
                and re.fullmatch(r"[0-9a-f]{64}", str(r.get("sha256")))
                and re.fullmatch(rf"artifact:.+/{r['sha256']}", str(r.get("uri")))
                for r in rows)):
        return False
    failed = sum(r["status"] != "ok" for r in rows)
    return (is_count(report.get("entry_count"), len(rows)) and is_count(report.get("failed_count"), failed)
            and report.get("status") == ("failed" if failed else "ok"))


def custody(root):
    """Require committed evidence that the store held the selected stream.

    That is the passing item 2 attestation of the stream, and the report of a
    `klt artifact verify MANIFEST` against the store with an `ok` row for exactly
    this entry. `selected` has already tied the block manifest's pin, the
    attestation and the manifest entry to one digest. A matching summary or
    rebuild, a `--local` or test-store run, or a public copy is not custody.
    """
    root = root.resolve()
    info = selected(root)
    if info["storage"] != "store":
        return info
    cite = record(root, info["commit"], BLOCK, "block manifest")["evidence"]["2"]
    attestation = record(root, info["commit"], info["attestation"], "item 2 attestation")
    if not passed_attestation(attestation, info["path"], info["sha256"]):
        die(f"{info['attestation']} is not a passing item 2 attestation of sha256:{info['sha256']}")
    path = cite.get("artifact_verification")
    if not path:
        die(f"item 2 of {BLOCK} names no artifact_verification: nothing committed says the store held {info['path']}")
    report = record(root, info["commit"], path, "store verification")
    if report.get("mode") != "store" or report.get("test_store"):
        die(f"{path} has mode {report.get('mode')!r}: only a verification against the store shows custody")
    if report.get("manifest") != info["manifest"]:
        die(f"{path} verified {report.get('manifest')!r} and not {info['manifest']}")
    if not consistent_verification(report):
        die(f"{path} is not a finished verification whose status and counts follow from its rows")
    rows = [r for r in report["entries"] if r["name"] == info["path"]]
    want = {"name": info["path"], "uri": info["uri"], "size": info["size"], "sha256": info["sha256"], "status": "ok"}
    if rows != [want]:
        die(f"{path} does not say the store held {info['path']} (sha256:{info['sha256']}, {info['size']} bytes)")
    return dict(info, verification=path)


def require_same_selection(selection, now):
    """Unrelated commits are fine. Every part of the selection must still agree."""
    if not isinstance(selection, dict) or not {"path", "sha256"} <= selection.keys():
        die("invalid verification selection; submit again with layout/verify.sh --submit-only")
    changed = sorted(k for k in {*now, *selection} - {"commit"} if now.get(k) != selection.get(k))
    if changed:
        die(f"the record selected {selection['path']} (sha256:{selection['sha256']}) before the rerun and now "
            f"selects {now['path']} (sha256:{now['sha256']}); changed: {', '.join(changed)}. Verify again")


def preflight(root, stage):
    """Check the checkout and, on attach, the job submitted for this selection."""
    current = selected(root)
    want = current["netlist_sha256"]
    if not (root / NETLIST).is_file() or sha256(root / NETLIST)[0] != want:
        die(f"the selected stream was routed from a netlist with SHA-256 {want}, which {root / NETLIST} is not", 2)
    if stage is not None:
        if not (stage / "netlist.v").is_file() or sha256(stage / "netlist.v")[0] != want:
            die("verification requires a stage with the selected stream's input netlist", 2)
        saved = load(stage / "verification.json", "selection from layout/verify.sh --submit-only at")
        require_same_selection(saved, current)
    # Use the checked commit, never a commit supplied by the stage.
    return current


def geometry_digest(stream):
    run = subprocess.run(["klt", "stats", "--geometry-digest", "--format", "json", str(stream)],
                         capture_output=True, text=True)
    if run.returncode:
        sys.stderr.write(run.stderr)
        die(f"klt stats exited {run.returncode} on {stream}")
    try:
        report = json.loads(run.stdout)
    except ValueError as e:
        die(f"cannot read klt stats report for {stream}: {e}")
    digest = report.get("geometry_digest") if isinstance(report, dict) else None
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        die(f"klt stats returned no valid geometry_digest for {stream}")
    return digest


def compare(root, selection, run):
    """Exit status of the regeneration check of the rerun collected in RUN.

    SELECTION is what `preflight` answered before the rerun. The job may have
    taken hours, so the record must still select that stream, whatever else has
    been committed since. Every value compared comes from SELECTION.
    """
    require_same_selection(selection, selected(root))
    check_route([], load(run / "pnr_response.json", "P&R response"), selection["netlist_sha256"],
                otherwise="the rerun says nothing about the selected stream")
    # A scratch collection is gzip-compressed whatever the size of its stream.
    regenerated = run / f"{TOP}.gds.gz"

    if selection["storage"] == "store":
        digest, size = sha256(regenerated, gzip.open)
        print(f"selected entry:     sha256:{selection['sha256']}  {selection['size']} bytes  {selection['path']}")
        print(f"regenerated stream: sha256:{digest}  {size} bytes  {regenerated}")
        if (digest, size) != (selection["sha256"], selection["size"]):
            print(f"error: the regenerated stream is not byte for byte the entry {selection['manifest']} names",
                  file=sys.stderr)
            return 1
        print("reproduced: the regenerated stream has the selected entry's SHA-256 and size")
        return 0

    # Read from the selected commit: the file on disk can change at any time.
    with tempfile.TemporaryDirectory() as tmp:
        reference = Path(tmp) / PurePosixPath(selection["path"]).name
        reference.write_bytes(committed(root, selection["commit"], selection["path"]))
        want = geometry_digest(reference)
    got = geometry_digest(regenerated)
    print(f"committed stream:   sha256:{selection['sha256']}  {selection['path']}")
    print(f"regenerated stream: sha256:{sha256(regenerated)[0]}  {regenerated}")
    print(f"committed geometry digest:   {want}")
    print(f"regenerated geometry digest: {got}")
    if got != want:
        print("error: the regenerated stream does not reproduce the committed geometry", file=sys.stderr)
        return 1
    print("reproduced: the regenerated stream has the committed stream's geometry digest")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("available")
    p.add_argument("kind", choices=KINDS)
    p.add_argument("out", type=Path)
    p = sub.add_parser("kind")
    p.add_argument("stage", type=Path)
    locked = argparse.ArgumentParser(add_help=False)
    locked.add_argument("stage", type=Path)
    locked.add_argument("--lock-fd", type=int, help="inherited descriptor on which the caller locked the stage")
    sub.add_parser("set-aside", parents=[locked])
    p = sub.add_parser("collect", parents=[locked])
    p.add_argument("out", type=Path)
    p.add_argument("--mode", choices=("direct", "attach"), default="direct")
    p.add_argument("--kind", choices=KINDS, help="for a stage that does not say; one that does must agree")
    sub.add_parser("selected")
    p = sub.add_parser("field")
    p.add_argument("selection", type=json.loads)
    p.add_argument("field")
    p = sub.add_parser("fetch")
    p.add_argument("selection", type=json.loads)
    p = sub.add_parser("request")
    p.add_argument("template")
    p.add_argument("selection", type=json.loads)
    p.add_argument("--url")
    p = sub.add_parser("bound")
    p.add_argument("report", type=Path)
    p.add_argument("selection", type=json.loads)
    sub.add_parser("custody")
    p = sub.add_parser("preflight")
    p.add_argument("stage", type=Path, nargs="?")
    p = sub.add_parser("compare")
    p.add_argument("selection", type=json.loads)
    p.add_argument("run", type=Path)
    args = ap.parse_args()

    if args.verb == "available":
        require_destination(ROOT, args.kind, args.out.resolve())
    elif args.verb == "kind":
        print(saved_kind(args.stage) or "")
    elif args.verb == "set-aside":
        lock_stage(args.stage, args.lock_fd)
        set_aside(args.stage)
    elif args.verb == "collect":
        out = args.out.resolve()
        lock_stage(args.stage, args.lock_fd)
        summary = collect(ROOT, args.stage.resolve(), out, args.mode, args.kind)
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
        print(json.dumps(selected(ROOT), indent=2))
    elif args.verb == "field":
        if args.field not in args.selection:
            die(f"the selection has no {args.field}", 2)
        print(args.selection[args.field])
    elif args.verb == "fetch":
        print(fetch(ROOT, args.selection)["path"])
    elif args.verb == "request":
        print(request(ROOT, args.template, args.selection, args.url))
    elif args.verb == "bound":
        bound(ROOT, args.report, args.selection)
    elif args.verb == "custody":
        print(json.dumps(custody(ROOT), indent=2))
    elif args.verb == "preflight":
        print(json.dumps(preflight(ROOT, args.stage)))
    else:
        sys.exit(compare(ROOT, args.selection, args.run))


if __name__ == "__main__":
    main()
