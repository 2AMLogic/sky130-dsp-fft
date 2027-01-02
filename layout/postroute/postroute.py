#!/usr/bin/env python3
"""Extract parasitics from a verified rerun of the selected route, time its
as-built netlist with them at the three signoff corners, and write one SDF per
corner (issue #342). See layout/README.md, "Extracted parasitics and SDF".

    layout/postroute/postroute.py STAGE_DIR WORK_DIR [--evidence FILE]

STAGE_DIR is the directory `layout/run.sh` staged the rerun in, after
`--attach` collected it. Nothing is read from it until its stream and as-built
netlist have been shown identical to those of the route item 2 of the block
manifest selects, and the reference files of that route to the blobs at HEAD.
WORK_DIR receives the
SPEF, SDF files, Tcl and logs (not committed); FILE receives the compact record
(default layout/postroute/evidence.json for the route in layout/out, and
postroute-evidence.json beside the stream for a later revision).

Standard library only; needs `openroad` and `klt` on PATH. A selected stream
that the artifact store holds is fetched and verified first, which also needs
KLT_ARTIFACT_BROKER.
"""

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import revision  # noqa: E402  which stream the record selects

ROOT = Path(__file__).resolve().parents[2]
TOP = "fft256_stream"
CORNERS = ("ss_100C_1v60", "tt_025C_1v80", "ff_n40C_1v95")
CLOCK_PORT, CLOCK_NS = "clk", 20.0
# The DATE header is the only run-dependent line in either file; it is pinned so
# that the recorded hashes are a property of the inputs.
FIXED_DATE = "1970-01-01T00:00:00Z"


def die(msg):
    sys.exit(f"error: {msg}")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def output(cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def geometry_digest(path):
    return json.loads(output(["klt", "stats", "--geometry-digest", "--format", "json", str(path)]))["geometry_digest"]


class Route(NamedTuple):
    """The selected route's files and where the records made from it go."""
    stream: Path
    tracked: bool  # whether Git holds the stream; else the artifact store does
    asbuilt: Path
    response: Path
    evidence: Path
    smoke: Path
    sha256: str = ""  # of the stream


def selected_route(root, fetch=False):
    """The route item 2 of the block manifest selects; with FETCH its stream is
    on disk and verified. The records in layout/postroute describe the historical
    route and stay with it; any other keeps its own beside its stream."""
    info = revision.fetch(root) if fetch else revision.selected(root)
    stream = root / info["path"]
    run, records, prefix = stream.parent, stream.parent, "postroute-"
    if info["path"] == revision.HISTORICAL:
        records, prefix = root / "layout/postroute", ""
    return Route(stream, info["storage"] == "git", run / f"{TOP}.asbuilt.v", run / "pnr_response.json",
                 records / f"{prefix}evidence.json", records / f"{prefix}smoke.json", info["sha256"])


def require_selected(root, route):
    """Fail unless the record still selects ROUTE, which was read before the run."""
    if selected_route(root) != route:
        die(f"the record no longer selects {route.stream.relative_to(root)} (sha256:{route.sha256}); run this again")


def require_committed(root, paths):
    """Fail unless each working copy is byte for byte the blob at HEAD.
    layout/out is also where layout/run.sh collects by default, so what is on
    disk there may be the rerun itself."""
    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            want = output(["git", "-C", str(root), "rev-parse", "--verify", f"HEAD:{rel}"])
        except subprocess.CalledProcessError:
            die(f"{rel} is not committed in Git, so the rerun has no reference to be compared with")
        if output(["git", "-C", str(root), "hash-object", "--no-filters", str(path)]) != want:
            die(f"{rel} differs from the committed file; restore it (git checkout HEAD -- {rel}) "
                "and collect the rerun elsewhere with FFT256_PNR_SCRATCH=1 and FFT256_PNR_OUT")


def pdk():
    pin = json.loads((ROOT / "verification/toolchain.json").read_text())["pdk"]
    root = Path(os.environ.get("PDK_ROOT", Path.home() / ".ciel"))
    base = root / "ciel/sky130/versions" / pin["revision"] / pin["variant"]
    if not base.is_dir():
        die(f"PDK revision {pin['revision']} is not installed under $PDK_ROOT")
    return pin, base


def verify_identity(stage, route):
    run = stage / ".klt/place-and-route"
    files = {k: run / f"{TOP}.{k}" for k in ("def", "gds", "v")}
    for path in files.values():
        if not path.is_file():
            die(f"the rerun is missing {path.name}; collect it with layout/run.sh --attach first")
    # A stream the store holds has no blob at HEAD: selected_route verified it.
    require_selected(ROOT, route)
    if sha256(route.stream) != route.sha256:
        die(f"{route.stream} is no longer the selected stream, sha256:{route.sha256}")
    require_committed(ROOT, (*([route.stream] if route.tracked else []), route.asbuilt, route.response))
    ident = {
        "committed": {
            f"gds_{'gz_' if route.stream.suffix == '.gz' else ''}sha256": sha256(route.stream),
            "gds_geometry_digest": geometry_digest(route.stream),
            "asbuilt_netlist_sha256": sha256(route.asbuilt),
        },
        "rerun": {
            "gds_geometry_digest": geometry_digest(files["gds"]),
            "asbuilt_netlist_sha256": sha256(files["v"]),
            "routed_def_sha256": sha256(files["def"]),
        },
    }
    submit = run / "par-submit.json"
    if submit.is_file():
        ident["rerun"]["batch_job_id"] = json.loads(submit.read_text()).get("job_id")
    response = stage / "response.json"
    if response.is_file():
        d = json.loads(response.read_text())
        ident["rerun"]["openroad_version"] = d.get("engine_version")
    for key in ("gds_geometry_digest", "asbuilt_netlist_sha256"):
        if ident["rerun"][key] != ident["committed"][key]:
            die(f"rerun {key} {ident['rerun'][key]} differs from the committed {ident['committed'][key]}")
    return files["def"], ident


def openroad(work, name, lines, inputs):
    script = work / f"{name}.tcl"
    script.write_text("\n".join(lines) + "\n")
    log = work / f"{name}.log"
    # A containerized openroad (klt's wrapper) sees its cwd, /tmp and the PDK;
    # this names the inputs outside them. A native binary ignores it.
    env = dict(os.environ, KLT_OPENROAD_INPUT_FILES="\n".join(str(p).replace("%", "%25") for p in inputs))
    with open(log, "w") as f:
        rc = subprocess.run(["openroad", "-no_init", "-exit", script.name], cwd=work, env=env,
                            stdout=f, stderr=subprocess.STDOUT).returncode
    text = log.read_text()
    # openroad -exit can return 0 after a Tcl error, so require the end marker.
    if rc or "===DONE===" not in text:
        die(f"openroad {name} failed (exit {rc}); see {log}")
    return text


def pin_date(path, pattern, repl):
    """Rewrite the one DATE header line of a SPEF or SDF file in place."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    done = False
    with open(path) as src, open(tmp, "w") as dst:
        for line in src:
            if not done and re.match(pattern, line):
                line, done = repl + "\n", True
            dst.write(line)
    if not done:
        die(f"no DATE header in {path.name}")
    tmp.replace(path)


def spef_nets(path):
    """{net name: has a nonzero total capacitance} for every *D_NET."""
    names, nets, in_map = {}, {}, False
    with open(path) as f:
        for line in f:
            if line.startswith("*NAME_MAP"):
                in_map = True
            elif line.startswith("*PORTS"):
                in_map = False
            elif in_map and line.startswith("*"):
                key, value = line.split()
                names[key] = value
            elif line.startswith("*D_NET"):
                _, key, cap = line.split()
                nets[names.get(key, key).replace("\\", "")] = float(cap) > 0
    return nets


# One row per net of the linked design: name, signal type, instance-pin drivers
# and loads, input ports (drivers) and output ports (loads).
CENSUS = r"""
set out [open census.tsv w]
foreach net [[ord::get_db_block] getNets] {
    set id 0; set il 0; set pd 0; set pl 0
    foreach it [$net getITerms] {
        if {[[$it getMTerm] getIoType] eq "OUTPUT"} {incr id} else {incr il}
    }
    foreach bt [$net getBTerms] {
        if {[$bt getIoType] eq "INPUT"} {incr pd} else {incr pl}
    }
    puts $out "[$net getName]\t[$net getSigType]\t$id\t$il\t$pd\t$pl"
}
close $out
# Every instance output pin, for classifying OpenSTA's unannotated drivers.
set out [open drivers.tsv w]
foreach inst [[ord::get_db_block] getInsts] {
    foreach it [$inst getITerms] {
        if {[[$it getMTerm] getIoType] ne "OUTPUT"} {continue}
        set net [$it getNet]
        if {$net eq "NULL"} {
            set state unconnected
        } else {
            set loads [llength [$net getBTerms]]
            foreach other [$net getITerms] {
                if {[[$other getMTerm] getIoType] ne "OUTPUT"} {incr loads}
            }
            set state [expr {$loads ? "loaded" : "net_without_load"}]
        }
        puts $out "[$inst getName]/[[$it getMTerm] getName]\t$state"
    }
}
close $out
"""


def census(tsv, spef):
    nets = spef_nets(spef)
    seen, total, eligible, annotated = set(), 0, 0, 0
    excluded = {"supply": 0, "no_pins": 0, "driver_without_load": 0, "load_without_driver": 0}
    missing = {"absent_from_spef": [], "zero_capacitance_in_spef": []}
    for line in Path(tsv).read_text().splitlines():
        name, sigtype, id_, il, pd, pl = line.split("\t")
        name = name.replace("\\", "")
        drivers, loads = int(id_) + int(pd), int(il) + int(pl)
        total += 1
        seen.add(name)
        if sigtype in ("POWER", "GROUND"):
            excluded["supply"] += 1
        elif not drivers and not loads:
            excluded["no_pins"] += 1
        elif not loads:
            excluded["driver_without_load"] += 1
        elif not drivers:
            excluded["load_without_driver"] += 1
        else:
            eligible += 1
            if nets.get(name):
                annotated += 1
            else:
                missing["zero_capacitance_in_spef" if name in nets else "absent_from_spef"].append(name)
    return {
        "linked_design_nets": total,
        "excluded": excluded,
        "eligible": eligible,
        "annotated": annotated,
        "unannotated": eligible - annotated,
        "unannotated_by_category": {k: {"count": len(v), "examples": sorted(v)[:10]} for k, v in missing.items()},
        "spef_d_nets": len(nets),
        "spef_d_nets_not_in_linked_design": len(set(nets) - seen),
    }


def unannotated_drivers(tsv, listed):
    """Count OpenSTA's unannotated driver pins by what they drive."""
    state = {}
    for line in Path(tsv).read_text().splitlines():
        pin, kind = line.split("\t")
        state[pin.replace("\\", "")] = kind
    counts = {"unconnected": 0, "net_without_load": 0, "loaded": 0, "not_an_instance_output": 0}
    for pin in listed:
        counts[state.get(pin.replace("\\", ""), "not_an_instance_output")] += 1
    return counts


def publish(evidence, record):
    """Replace the evidence file, only with a record whose coverage is complete."""
    cov = record["coverage"]
    pins = cov["opensta_unannotated_drivers_by_category"]
    if (not cov["annotated"] or cov["unannotated"] or cov["opensta_partially_unannotated_drivers"]
            or pins["loaded"] or pins["not_an_instance_output"]):
        die(f"annotation coverage is incomplete: {cov['annotated']} of {cov['eligible']} eligible nets; "
            f"{evidence} was not written")
    write_json(evidence, record)


def write_json(path, record):
    """Atomically replace `path` with `record`, through a temporary file private
    to this writer, so a reader always sees one complete document."""
    file = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                       prefix=f".{path.name}.", suffix=".tmp", delete=False)
    tmp = Path(file.name)
    try:
        with file:
            json.dump(record, file, indent=2)
            file.write("\n")
        tmp.chmod(0o644)  # the temporary file is created owner-only
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def marked(text, key):
    m = re.search(rf"^KLT342 {key} (.*)$", text, re.M)
    if not m:
        die(f"no {key} in the OpenROAD log")
    return m.group(1).strip()


def time_route(work, def_path, netlist, estimates, extra_tcl=()):
    """Extract `def_path` and time `netlist` with the SPEF at the three corners.
    `estimates` holds the P&R response's per-corner entries; `extra_tcl` runs at
    the end of each corner's session, its output in WORK/sta_<corner>.log.

    Returns the results (`coverage`, `corners`) with what produced them, as the
    fields of a record: `tools`, `pdk`, `constraints`, and the extraction in
    two parts, `rc` (the interconnect corner and its input hashes) and `spef`,
    so that a caller can place fields of its own between them."""
    pin, base = pdk()
    hd = base / "libs.ref/sky130_fd_sc_hd"
    lefs = [hd / "techlef/sky130_fd_sc_hd__nom.tlef", hd / "lef/sky130_fd_sc_hd.lef"]
    rules = base / "libs.tech/librelane/rules.openrcx.sky130A.nom.calibre"
    libs = {c: hd / f"lib/sky130_fd_sc_hd__{c}.lib" for c in CORNERS}
    lef_tcl = [f"read_lef {{{p}}}" for p in lefs]

    spef = work / f"{TOP}.nom.spef"
    openroad(work, "extract", lef_tcl + [
        f"read_def {{{def_path}}}",
        "define_process_corner -ext_model_index 0 X",
        f"extract_parasitics -ext_model_file {{{rules}}}",
        f"write_spef {{{spef}}}",
        "puts ===DONE===",
    ], [*lefs, rules, def_path])
    pin_date(spef, r"\*DATE ", f'*DATE "{FIXED_DATE}"')
    print(f"extracted {spef.name}", flush=True)

    corners, coverage = {}, None
    for corner in CORNERS:
        sdf = work / f"{TOP}.{corner}.sdf"
        text = openroad(work, f"sta_{corner}", lef_tcl + [
            f"read_liberty {{{libs[corner]}}}",
            f"read_verilog {{{netlist}}}",
            f"link_design {TOP}",
            "set_cmd_units -time ns -capacitance pF",
            f"create_clock -name {CLOCK_PORT} -period {CLOCK_NS} [get_ports {CLOCK_PORT}]",
            "set_propagated_clock [all_clocks]",
            f"read_spef {{{spef}}}",
            CENSUS,
            "report_parasitic_annotation -report_unannotated",
            'puts "KLT342 setup [sta::worst_slack -max]"',
            'puts "KLT342 hold [sta::worst_slack -min]"',
            'puts "KLT342 setup_tns [sta::total_negative_slack -max]"',
            'puts "KLT342 hold_tns [sta::total_negative_slack -min]"',
            "report_checks -path_delay max -format full_clock_expanded -digits 4",
            "report_checks -path_delay min -format full_clock_expanded -digits 4",
            f"write_sdf -divider . -include_typ {{{sdf}}}",
            *extra_tcl,
            "puts ===DONE===",
        ], [*lefs, libs[corner], netlist])
        pin_date(sdf, r" \(DATE ", f' (DATE "{FIXED_DATE}")')
        cov = census(work / "census.tsv", spef)
        for key, label in (("unannotated", "unannotated"), ("partially unannotated", "partially_unannotated")):
            m = re.search(rf"Found (\d+) {key} drivers", text)
            if not m:
                die(f"report_parasitic_annotation printed no {key} driver count")
            cov[f"opensta_{label}_drivers"] = int(m.group(1))
        # The pin names follow the count line, one per line, indented.
        listed = re.search(r"Found \d+ unannotated drivers\.\n((?: .*\n)*)", text).group(1).split()
        if len(listed) != cov["opensta_unannotated_drivers"]:
            die("could not read OpenSTA's list of unannotated drivers")
        cov["opensta_unannotated_drivers_by_category"] = unannotated_drivers(work / "drivers.tsv", listed)
        if coverage is not None and cov != coverage:
            die("annotation coverage differs between corners")
        coverage = cov
        est = estimates[corner]
        corners[corner] = {
            "liberty_file": libs[corner].name,
            "liberty_sha256": sha256(libs[corner]),
            "rc_basis": "OpenRCX extraction of the routed DEF, nom rules",
            "worst_setup_slack_ns": round(float(marked(text, "setup")), 4),
            "worst_hold_slack_ns": round(float(marked(text, "hold")), 4),
            "total_negative_setup_slack_ns": round(float(marked(text, "setup_tns")), 2),
            "total_negative_hold_slack_ns": round(float(marked(text, "hold_tns")), 2),
            "estimate_worst_setup_slack_ns": est["setup_slack_ns"],
            "estimate_worst_hold_slack_ns": est["hold_slack_ns"],
            "sdf_file": sdf.name,
            "sdf_bytes": sdf.stat().st_size,
            "sdf_sha256": sha256(sdf),
        }
        print(f"{corner}: setup {corners[corner]['worst_setup_slack_ns']} ns, "
              f"hold {corners[corner]['worst_hold_slack_ns']} ns", flush=True)

    return {
        "tools": {
            "openroad": output(["openroad", "-version"]).split()[0],
            "klt": output(["klt", "--version"]).split()[-1],
        },
        "pdk": {"variant": pin["variant"], "revision": pin["revision"]},
        "rc": {
            "interconnect_corner": "nom, used at all three Liberty corners",
            "inputs": {p.name: sha256(p) for p in [*lefs, rules]},
        },
        "spef": {"spef_bytes": spef.stat().st_size, "spef_sha256": sha256(spef)},
        "constraints": {"clock_port": CLOCK_PORT, "clock_period_ns": CLOCK_NS, "propagated": True,
                        "io_delays": None},
        "coverage": coverage,
        "corners": corners,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stage", type=Path)
    ap.add_argument("work", type=Path)
    ap.add_argument("--evidence", type=Path)
    args = ap.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)

    route = selected_route(ROOT, fetch=True)
    evidence = args.evidence or route.evidence
    def_path, identity = verify_identity(args.stage.resolve(), route)
    print("rerun identity matches the committed stream and netlist", flush=True)
    estimates = {c["name"]: c for c in json.loads(route.response.read_text())["corners"]}
    timed = time_route(work, def_path, route.asbuilt, estimates)

    record = {
        "issue": 342,
        "identity": identity,
        "tools": timed["tools"],
        "pdk": timed["pdk"],
        "extraction": {
            "engine": "OpenROAD extract_parasitics (OpenRCX)",
            **timed["rc"],
            "routed_def_sha256": identity["rerun"]["routed_def_sha256"],
            **timed["spef"],
        },
        "constraints": timed["constraints"],
        "netlist": {"file": str(route.asbuilt.relative_to(ROOT)), "sha256": identity["committed"]["asbuilt_netlist_sha256"]},
        "coverage": timed["coverage"],
        "corners": timed["corners"],
    }
    require_selected(ROOT, route)
    publish(evidence, record)
    print(f"wrote {evidence}")


if __name__ == "__main__":
    main()
