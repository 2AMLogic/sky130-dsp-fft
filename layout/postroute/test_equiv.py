"""Guard the register correspondence and partial-coverage accounting on small cones."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import equiv


def design(offset, aliases, clock_cell="buf_4"):
    clk, data, enable, clock_net = range(offset, offset + 4)
    ports = {n: {"direction": "input", "bits": [b]} for n, b in
             (("clk", clk), ("data", data), ("enable", enable))}
    cells, nets = {}, {}

    def cell(name, kind, pins, output):
        cells[name] = {
            "type": "sky130_fd_sc_hd__" + kind,
            "connections": {p: [b] for p, b in pins.items()},
            "port_directions": {p: "output" if p == output else "input" for p in pins},
        }

    buf_out = "X" if clock_cell == "buf_4" else "Y"
    cell("tree", clock_cell, {"A": clk, buf_out: clock_net}, buf_out)
    for i, names in enumerate(aliases):
        q = offset + 4 + i
        cell(f"ff{q}", "edfxtp_1", {"D": data, "DE": enable, "CLK": clock_net, "Q": q}, "Q")
        nets.update({n: {"bits": [q], "hide_name": 0} for n in names})
    ports["result"] = {"direction": "output", "bits": [offset + 4]}
    return equiv.Design({"ports": ports, "cells": cells, "netnames": nets})


class RegisterCuts(unittest.TestCase):
    def test_alias_must_identify_one_q_on_each_side(self):
        gold = design(10, [["child/q", "parent_wire"]])
        gate = design(20, [["parent_wire"]])
        pairs, unmatched = equiv.match(gold, gate)
        self.assertEqual(list(pairs), ["parent_wire"])
        self.assertEqual(unmatched, {"gold": [], "gate": []})
        self.assertEqual(gold.leaves[14], gate.leaves[24])

        # Two different routed Q drivers now have names from the same gold Q.
        ambiguous = design(30, [["parent_wire"], ["child/q"]])
        pairs, unmatched = equiv.match(gold, ambiguous)
        self.assertFalse(pairs)
        self.assertEqual([r["instance"] for r in unmatched["gold"]], ["ff14"])
        self.assertEqual([r["instance"] for r in unmatched["gate"]], ["ff34", "ff35"])
        self.assertEqual(len({gold.leaves[14], ambiguous.leaves[34], ambiguous.leaves[35]}), 3)

    def test_register_requires_every_pin_and_a_proven_clock(self):
        for verdict, clock_cell, regs, pins in [
            ("equivalent", "buf_4", 1, 1),
            ("inconclusive", "buf_4", 0, 0),
            ("counterexample", "buf_4", 0, 0),
            ("equivalent", "inv_1", 0, 1),
        ]:
            with self.subTest(verdict=verdict, clock_cell=clock_cell), tempfile.TemporaryDirectory() as work:
                gold = design(10, [["q"]])
                gate = design(20, [["q"]], clock_cell)
                pairs, _ = equiv.match(gold, gate)

                with patch.object(equiv, "prove", side_effect=[{"status": verdict}, {"status": "equivalent"}]) as run:
                    record = equiv.prove_groups(Path(work), gold, gate, pairs, None)
                registers, outputs = run.call_args_list
                self.assertEqual(registers.args[4], [("q/D", 11, 21), ("q/DE", 12, 22)])
                self.assertEqual(outputs.args[4], [("result", 14, 24)])
                self.assertEqual(record["coverage"]["registers_proven"], regs)
                self.assertEqual(record["coverage"]["registers_total"], 1)
                self.assertEqual(record["coverage"]["pin_bits_proven"], {"D": pins, "DE": pins})
                self.assertEqual(record["coverage"]["output_bits_proven"], 1)
                self.assertEqual(record["clock"]["unproven_matched"], ["q"] if clock_cell == "inv_1" else [])


class InputSnapshot(unittest.TestCase):
    def test_sources_replaced_after_staging_do_not_reach_the_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            synth, routed, liberty = root / "synth.v", root / "routed.v", root / "base/libs.ref/lib/lib/cells.lib"
            liberty.parent.mkdir(parents=True)
            originals = {synth: "synth\n", routed: "sky130_fd_sc_hd__and2_1 _28_ (\n", liberty: "library\n"}
            for path, text in originals.items():
                path.write_text(text)
            digests = {path: equiv.sha256(path) for path in originals}
            read = {}

            def flatten(work, side, source, lib):
                read[side] = source.read_text(), lib.read_text()
                for path in originals:  # The checkout changes while the proof is running.
                    path.write_text("replaced\n")
                gold = design(10, [["q"]])
                return gold if side == "gold" else design(20, [["q"]])

            def prove(work, group, *args):
                mutant = group.endswith("-mutant")
                return {"group": group, "status": "counterexample" if mutant else "equivalent",
                        "port_map_sha256": "ports", "klt_input_hash": group,
                        "counterexample": {"confirmed_by_simulation": mutant}}

            def prove_groups(*args):
                return {"groups": [prove(None, equiv.CONTROL_GROUP)],
                        "coverage": dict.fromkeys(("registers_proven", "registers_total",
                                                   "output_bits_proven", "output_bits_total"), 1)}

            pin = {"library": "lib", "liberty_file": "cells.lib"}
            work = root / "work"
            work.mkdir()
            with patch.multiple(equiv, ROOT=root, SYNTH=synth, ASBUILT=routed,
                                PINNED={synth: digests[synth], routed: digests[routed]},
                                LIB_HASH=digests[liberty], pdk=lambda: (pin, root / "base"),
                                output=lambda cmd: "version", flatten=flatten, prove=prove,
                                prove_groups=prove_groups), patch("builtins.print"):
                equiv.run(work)

            library = originals[liberty]
            self.assertEqual(read, {"gold": (originals[synth], library), "gate": (originals[routed], library),
                                    "mutant": ("sky130_fd_sc_hd__or2_1 _28_ (\n", library)})
            record = json.loads((work / "evidence.json").read_text())
            self.assertEqual(record["netlists"], {"synth.v": digests[synth], "routed.v": digests[routed]})

    def test_staged_bytes_must_match_the_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "netlist.v"
            source.write_text("changed\n")
            with self.assertRaisesRegex(ValueError, "pinned input"):
                equiv.stage(Path(tmp), {"synth.v": (source, "0" * 64)})
