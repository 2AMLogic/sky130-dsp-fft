"""Tests for the reproducible FFT characterization table (`sim/characterization.py`)."""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from sim import characterization as ch
from sim import fixedpoint_model as fm
from sim import vectors

ROOT = Path(__file__).resolve().parent.parent

SOURCE_FILES = (
    "spec/fft-rows.json",
    "spec/decisions/0006-growth-schedule.md",
    "manifests/sky130-dsp-fft.json",
    "manifests/design-evidence-tiers.md",
    "rtl/params/fft64.params",
    "rtl/params/fft256.params",
    "rtl/params/fft256.candidate.params",
    "rtl/params/fft1024.params",
    "measurements/model-sizes.json",
    "measurements/rtl-exact.json",
    "rtl/params/fft256.w12.params",
    "rtl/params/fft256.w18.params",
    "measurements/schedule-sweep.json",
    "measurements/fft256-candidate.json",
    "measurements/fft256-smoke.json",
    "measurements/overflow-range.json",
    "timing/fft256.sta.report.json",
    "timing/fft256.sta.all-corners.report.json",
    "timing/fft256.clk20ns.sta.report.json",
    "synth/fft256.synth.report.json",
    "synth/fft256.clk20ns.synth.report.json",
    ch.POSTROUTE_STA_SOURCE,
    ch.PNR_SOURCE,
    ch.DRC_SOURCE,
    ch.LVS_SOURCE,
    ch.ERC_SOURCE,
    ch.SDF_SMOKE_SOURCE,
)

SELECTED_256 = ch.ConfigKey(
    size=256,
    input_width=16,
    output_width=16,
    stage_widths=(17, 18, 19, 20, 21, 22, 23, 24),
    twiddle_width=16,
)

RUNNER_UP_256 = ch.ConfigKey(
    size=256,
    input_width=16,
    output_width=16,
    stage_widths=(17, 17, 18, 18, 19, 19, 20, 20),
    twiddle_width=16,
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_repo_sources(dst: Path) -> None:
    for rel in SOURCE_FILES:
        src_path = ROOT / rel
        dst_path = dst / rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst_path)


def _numpy_min_sqnr_db(params, frames: int) -> tuple[float, int]:
    """Minimum frame-wise `random50` SQNR (dB) and overflow component count.

    Deliberately not built on `reference.set_sqnr_db` or `score_set`: the
    reference transform (`numpy.fft.fft`) and the power-ratio formula are both
    independent of the code that produced the committed record.
    """
    import numpy as np

    data = vectors.generate_frames(
        "random50", n=params.size, width=params.input_width, frames=frames
    )
    model = fm.FixedPointFFT(params)
    sqnrs = []
    for frame in data:
        res = model.run(frame.real.astype(np.int64), frame.imag.astype(np.int64))
        cand = (res.re + 1j * res.im) * 2.0**res.total_shift
        ref = np.fft.fft(frame)
        signal = np.sum(np.abs(ref) ** 2)
        error = np.sum(np.abs(cand - ref) ** 2)
        sqnrs.append(10.0 * np.log10(signal / error))
    return float(min(sqnrs)), sum(model.stats.overflow)


class CharacterizationTests(unittest.TestCase):
    def test_clean_checkout_regeneration_is_byte_for_byte_identical_and_read_only(self):
        before = {rel: _sha256_file(ROOT / rel) for rel in SOURCE_FILES}

        first = ch.render_markdown(ROOT).encode("utf-8")
        second = ch.render_markdown(ROOT).encode("utf-8")
        self.assertEqual(first, second)

        committed = (ROOT / "measurements" / "fft-characterization.md").read_bytes()
        self.assertEqual(first, committed)

        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ch.main(["--root", str(ROOT), "--check"])
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())

        after = {rel: _sha256_file(ROOT / rel) for rel in SOURCE_FILES}
        self.assertEqual(before, after)

    def test_check_rejects_crlf_and_write_restores_generated_utf8_bytes(self):
        generated = ch.render_markdown(ROOT).encode("utf-8")
        crlf = generated.replace(b"\n", b"\r\n")
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "characterization.md"
            target.write_bytes(crlf)
            err = io.StringIO()
            with (
                contextlib.redirect_stderr(err),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(ch.main(["--check", str(target)]), 1)
                self.assertIn("differs from a fresh regeneration", err.getvalue())
                self.assertEqual(target.read_bytes(), crlf)
                self.assertEqual(ch.main(["--write", str(target)]), 0)
                self.assertEqual(target.read_bytes(), generated)
                self.assertEqual(ch.main(["--check", str(target)]), 0)

    def test_spec_rows_provisional_status_and_item8_gaps_are_visible(self):
        report = ch.build_characterization(ROOT)
        md = ch.render_markdown(ROOT)

        self.assertEqual(report.spec_status, "proposed")
        self.assertEqual(report.missing_sources, [])
        self.assertEqual(report.rejections, [])

        for row_id in (
            "fft-size",
            "input-output-width",
            "internal-growth-and-scaling",
            "sqnr-vs-double-precision",
            "overflow",
            "clock",
            "area-budget",
            "storage",
            "signoff",
        ):
            self.assertIn(f"`{row_id}`", md)

        self.assertIn("proposed", md)
        self.assertIn("provisional", md.lower())
        self.assertIn("manifests/design-evidence-tiers.md", md)
        self.assertIn("post-route", md.lower())
        self.assertIn("Fmax", md)
        self.assertIn("power", md.lower())
        self.assertIn("area", md.lower())
        self.assertIn("python3 -m sim.characterization", md)

    def test_configurations_preserve_failed_evidence_revisions_units_and_corners(self):
        report = ch.build_characterization(ROOT)
        md = ch.render_markdown(ROOT)

        selected_model = [e for e in report.model_entries if e.config == SELECTED_256]
        self.assertEqual(len(selected_model), 5)
        cand_entry = next(
            e
            for e in selected_model
            if e.source_path == "measurements/fft256-candidate.json"
        )
        self.assertEqual(cand_entry.worst_set, "random50")
        self.assertEqual(cand_entry.worst_sqnr.value, 65.6481)
        self.assertEqual(cand_entry.corner, "N/A")
        self.assertEqual(
            cand_entry.recorded_param_sha256,
            "427427419057361f7bcbca9080a317bcaab7c06c434c8c2597e2c0aecf66f397",
        )
        self.assertIn("761f76396f40", cand_entry.design_revision)

        smoke_entries = [
            e
            for e in selected_model
            if e.source_path == "measurements/fft256-smoke.json"
        ]
        self.assertEqual(len(smoke_entries), 3)
        for entry in smoke_entries:
            self.assertEqual(entry.corner, "N/A")
            self.assertEqual(entry.worst_sqnr.value, 65.65)
        # the third record is the smoke run of the RTL generated after issue
        # #374, under the parameter file as it is committed today
        self.assertEqual(
            [entry.recorded_param_sha256 for entry in smoke_entries],
            ["0016f2bd85c2a7910db3af813e48efba2f082d7d1880d53242d96fc65f1273d8"] * 2
            + ["4dc73c1bb9612048801f39a8289993f5d9561307614a5eeaeb0b62cde2e4f856"],
        )
        self.assertEqual(
            smoke_entries[2].recorded_param_sha256,
            hashlib.sha256((ROOT / "rtl/params/fft256.params").read_bytes()).hexdigest(),
        )

        sweep_entries = [
            e
            for e in report.model_entries
            if e.source_path == "measurements/schedule-sweep.json"
        ]
        self.assertEqual(len(sweep_entries), 9)
        front_loaded = next(
            e
            for e in sweep_entries
            if e.config.stage_widths == (18, 20, 21, 22, 22, 22, 22, 22)
        )
        self.assertEqual(front_loaded.worst_sqnr.value, 53.4264)
        self.assertEqual(front_loaded.design_revision, "unknown")
        self.assertFalse(front_loaded.meets_proposed_threshold)

        size_entries = [
            e
            for e in report.model_entries
            if e.source_path == "measurements/model-sizes.json"
        ]
        self.assertEqual({e.config.size for e in size_entries}, {64, 256, 1024})
        fft1024 = next(e for e in size_entries if e.config.size == 1024)
        self.assertEqual(fft1024.worst_sqnr.value, 59.6648)
        self.assertEqual(fft1024.design_revision, "unknown")

        runner_up_rtl = [e for e in report.rtl_entries if e.config == RUNNER_UP_256]
        self.assertEqual(len(runner_up_rtl), 1)
        self.assertFalse(runner_up_rtl[0].bit_exact)
        self.assertEqual(runner_up_rtl[0].mismatches, 512)
        self.assertEqual(runner_up_rtl[0].samples, 512)
        self.assertEqual(runner_up_rtl[0].corner, "N/A")
        self.assertIn("512/512", md)
        self.assertIn("nominal 2^4", runner_up_rtl[0].status_note)
        self.assertIn(
            "dut=(-10470,3329) model=(-654,208)", runner_up_rtl[0].status_note
        )
        self.assertNotIn("exactly 2^", runner_up_rtl[0].status_note)

        control = next(e for e in report.rtl_entries if ".controls[1]" in e.locator)
        self.assertEqual(
            control.config,
            ch.ConfigKey(256, 16, 16, (17, 18, 18, 19, 19, 20, 20, 21), 16),
        )
        self.assertEqual(control.source_path, "measurements/fft256-candidate.json")
        self.assertIn("records[0].runner_up.rtl_vs_model.controls[1]", control.locator)
        self.assertEqual(control.design_revision, runner_up_rtl[0].design_revision)
        self.assertIs(control.bit_exact, False)
        self.assertIsNone(control.mismatches)
        self.assertIsNone(control.samples)
        self.assertEqual(control.recorded_param_sha256, "")
        control_line = next(line for line in md.splitlines() if ".controls[1]" in line)
        self.assertIn("missing/missing", control_line)
        self.assertIn("nominal 2^3", control_line)
        self.assertIn("other 6 sweep schedules", md)
        self.assertIn("6 of 9 sweep configurations lack RTL records", md)
        self.assertIn("7 of 9 lack amplitude-sweep records", md)

        self.assertGreaterEqual(len(report.overflow_range_entries), 4)
        for ovf in report.overflow_range_entries:
            self.assertEqual(ovf.corner, "N/A")
            self.assertEqual(ovf.random_max_no_overflow, 0.92)
            self.assertEqual(ovf.random_first_overflow, 0.93)
            self.assertEqual(ovf.tone_max_no_overflow, 1.0)

        self.assertIn("timing/fft256.sta.all-corners.report.json", md)
        self.assertIn("timing/fft256.clk20ns.sta.report.json", md)
        self.assertIn("synth/fft256.synth.report.json", md)
        self.assertIn("synth/fft256.clk20ns.synth.report.json", md)
        self.assertIn("ss_100C_1v60", md)
        self.assertIn("tt_025C_1v80", md)
        self.assertIn("ff_n40C_1v95", md)

    def test_independent_sqnr_recomputation_matches_candidate_record(self):
        candidate = json.loads(
            (ROOT / "measurements" / "fft256-candidate.json").read_bytes()
        )["records"][0]["recommended"]
        recorded = candidate["model"]["sets"]["random50"]
        params_path = ROOT / candidate["parameter_file"]
        params = fm.load_params(str(params_path))
        self.assertEqual(list(params.stage_widths), candidate["stage_widths"])
        self.assertEqual(params.twiddle_width, candidate["twiddle_width"])

        min_sqnr, overflow = _numpy_min_sqnr_db(params, vectors.FRAMES_PER_SET)
        self.assertEqual(recorded["min_sqnr_db"], 65.6481)
        self.assertEqual(round(min_sqnr, 4), recorded["min_sqnr_db"])
        self.assertAlmostEqual(min_sqnr, 65.64807667, places=6)
        self.assertEqual(overflow, 0)
        self.assertEqual(recorded["overflow_components"], overflow)

        # Negative control: the same scoring path must see a bad schedule.
        with tempfile.TemporaryDirectory() as d:
            alt_path = Path(d) / "front_loaded.params"
            alt_path.write_text(
                params_path.read_text(encoding="utf-8").replace(
                    "stage_widths=17,18,19,20,21,22,23,24",
                    "stage_widths=18,20,21,22,22,22,22,22",
                ),
                encoding="utf-8",
            )
            alt_sqnr, _ = _numpy_min_sqnr_db(fm.load_params(str(alt_path)), 10)
        self.assertLess(alt_sqnr, 60.0)

    def test_smoke_rtl_preserves_partial_and_uneven_input_coverage(self):
        rel = "measurements/fft256-smoke.json"
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            path = tmp / rel
            data = json.loads(path.read_bytes())
            record = data["records"][0]
            record["vectors"]["sets"].pop("tone90")
            record["vectors"].pop("stimulus_sha256")
            record["sqnr_simulated"]["sets"].pop("tone90")
            record["rtl_vs_model"]["samples"] = 3 * 100 * 256
            path.write_text(json.dumps(data), encoding="utf-8")

            report = ch.build_characterization(tmp)
            rtl = next(
                e
                for e in report.rtl_entries
                if e.source_path == rel and e.locator.startswith("records[0]")
            )
            self.assertIn("3/4 spec sets", rtl.input_set_desc)
            self.assertIn("missing tone90", rtl.input_set_desc)
            for name in ("random50", "random70", "tone50"):
                self.assertIn(name, rtl.input_set_desc)
            self.assertIs(rtl.bit_exact, True)
            self.assertEqual(rtl.format_counts(), "0/76800")

            record["vectors"]["sets"]["random70"]["frames"] = 20
            record["rtl_vs_model"]["samples"] = 220 * 256
            path.write_text(json.dumps(data), encoding="utf-8")
            md = ch.render_markdown(tmp)
            row = next(line for line in md.splitlines() if "0/56320" in line)
            self.assertIn("`random70` (20 frames)", row)
            self.assertIn("missing tone90", row)

    def test_synthesis_table_identifies_top_and_schedule_per_record(self):
        md = ch.render_markdown(ROOT)
        synth_table = md.split("### 6.2 ")[1].split("### 6.3 ")[0]
        smoke_rows = [
            line for line in synth_table.splitlines() if "legacy smoke synth" in line
        ]
        self.assertEqual(len(smoke_rows), 2)
        for row in smoke_rows:
            self.assertIn("| `fft256` |", row)
            self.assertIn(SELECTED_256.format_schedule(), row)
            self.assertIn("| 61525 |", row)
        runner_up = next(
            line
            for line in synth_table.splitlines()
            if "candidate runner_up synth" in line
        )
        self.assertIn("| `fft256_stream` |", runner_up)
        self.assertIn(RUNNER_UP_256.format_schedule(), runner_up)
        self.assertIn("| 58433 |", runner_up)

    def test_distinguishes_missing_zero_and_exact_inf_sqnr_and_incomplete_coverage(
        self,
    ):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            ms_path = tmp / "measurements" / "model-sizes.json"
            data = json.loads(ms_path.read_text(encoding="utf-8"))
            data["records"][0]["sets"] = {
                "random50": {"min_sqnr_db": 0.0, "overflow_components": 0},
                "random70": {"min_sqnr_db": "inf", "overflow_components": 0},
                "tone50": {"min_sqnr_db": None, "overflow_components": None},
            }
            data["records"][1]["sets"] = {
                "random50": {"min_sqnr_db": "inf", "overflow_components": 0},
                "random70": {"min_sqnr_db": "inf", "overflow_components": 0},
                "tone50": {"min_sqnr_db": "inf", "overflow_components": 0},
                "tone90": {"min_sqnr_db": "inf", "overflow_components": 0},
            }
            ms_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        e64 = next(
            e
            for e in report.model_entries
            if e.source_path == "measurements/model-sizes.json" and e.config.size == 64
        )
        self.assertEqual(e64.sets["random50"].sqnr.kind, "finite")
        self.assertEqual(e64.sets["random50"].sqnr.value, 0.0)
        self.assertEqual(e64.sets["random70"].sqnr.kind, "exact_inf")
        self.assertEqual(e64.sets["tone50"].sqnr.kind, "missing")
        self.assertIsNone(e64.sets["tone50"].overflow_components)
        self.assertEqual(e64.sets["tone90"].sqnr.kind, "missing")
        self.assertEqual(e64.worst_sqnr.kind, "finite")
        self.assertEqual(e64.worst_sqnr.value, 0.0)
        self.assertEqual(e64.worst_set, "random50")
        self.assertIs(e64.meets_proposed_threshold, False)
        self.assertFalse(e64.input_complete)
        self.assertEqual(e64.missing_sets, ("tone50", "tone90"))
        self.assertIn("incomplete", e64.input_coverage_label)
        self.assertIn("0.0000", md)
        self.assertIn("+inf (exact)", md)
        self.assertIn("missing", md)
        self.assertIn("incomplete", md)

        e1024 = next(
            e
            for e in report.model_entries
            if e.source_path == "measurements/model-sizes.json"
            and e.config.size == 1024
        )
        self.assertEqual(e1024.worst_sqnr.kind, "exact_inf")
        self.assertTrue(e1024.input_complete)
        self.assertTrue(e1024.meets_proposed_threshold)

    def test_missing_sqnr_keeps_worst_available_without_awarding_pass(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            source = tmp / "measurements/model-sizes.json"
            data = json.loads(source.read_text(encoding="utf-8"))
            del data["records"][0]["sets"]["tone90"]["overflow_components"]
            del data["records"][1]["sets"]["random50"]
            source.write_text(json.dumps(data), encoding="utf-8")
            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        entry = next(e for e in report.model_entries if e.config.size == 1024)
        self.assertEqual(entry.worst_sqnr.value, 61.9034)
        self.assertEqual(entry.worst_set, "tone50")
        self.assertIsNone(entry.meets_proposed_threshold)
        row = next(
            line for line in md.splitlines() if "model-sizes.json`#records[1]" in line
        )
        self.assertIn("incomplete (3/4 spec sets", row)
        self.assertIn("missing (vs >= 60 dB)", row)
        self.assertNotIn("PASS", row)

        overflow_missing = next(e for e in report.model_entries if e.config.size == 64)
        self.assertFalse(overflow_missing.input_complete)
        self.assertIs(overflow_missing.meets_proposed_threshold, True)

    def test_missing_rtl_bit_exact_flag_preserves_counts_and_unknown_status(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            smoke_path = tmp / "measurements/fft256-smoke.json"
            smoke = json.loads(smoke_path.read_text(encoding="utf-8"))
            del smoke["records"][0]["rtl_vs_model"]["bit_exact"]
            smoke_path.write_text(json.dumps(smoke), encoding="utf-8")
            cand_path = tmp / "measurements/fft256-candidate.json"
            candidate = json.loads(cand_path.read_text(encoding="utf-8"))
            del candidate["records"][0]["recommended"]["rtl_vs_model"]["bit_exact"]
            cand_path.write_text(json.dumps(candidate), encoding="utf-8")
            md = ch.render_markdown(tmp)

        for locator, counts in (
            ("fft256-smoke.json`#records[0].rtl_vs_model", "0/102400"),
            ("fft256-candidate.json`#records[0].recommended.rtl_vs_model", "0/512"),
        ):
            with self.subTest(locator=locator):
                row = next(line for line in md.splitlines() if locator in line)
                self.assertIn(f"{counts} | `missing`", row)
                self.assertNotIn("FAIL", row)
                self.assertNotIn("PASS", row)

    def test_non_spec_sets_do_not_change_the_reported_worst_spec_sqnr(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            source = tmp / "measurements/model-sizes.json"
            data = json.loads(source.read_text(encoding="utf-8"))
            data["records"][0]["sets"]["extra"] = {"min_sqnr_db": 1.0}
            source.write_text(json.dumps(data), encoding="utf-8")
            report = ch.build_characterization(tmp)

        entry = next(e for e in report.model_entries if e.config.size == 64)
        self.assertEqual(entry.worst_set, "random50")
        self.assertIs(entry.meets_proposed_threshold, True)

    def test_item8_digital_citation_is_recognized(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            source = tmp / "manifests/sky130-dsp-fft.json"
            data = json.loads(source.read_text(encoding="utf-8"))
            data["evidence"]["8.digital"] = {
                "file": "measurements/fft-characterization.md"
            }
            source.write_text(json.dumps(data), encoding="utf-8")
            self.assertTrue(ch.build_characterization(tmp).manifest_item8_cited)

    def test_missing_sources_remain_visible(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            (tmp / "measurements" / "overflow-range.json").unlink()
            (tmp / "measurements" / "model-sizes.json").unlink()
            (tmp / "timing" / "fft256.clk20ns.sta.report.json").unlink()

            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        missing_paths = {m.path for m in report.missing_sources}
        self.assertIn("measurements/overflow-range.json", missing_paths)
        self.assertIn("measurements/model-sizes.json", missing_paths)
        self.assertIn("timing/fft256.clk20ns.sta.report.json", missing_paths)

        self.assertFalse(any(e.config.size in (64, 1024) for e in report.model_entries))
        self.assertIn("measurements/overflow-range.json", md)
        self.assertIn("measurements/model-sizes.json", md)
        self.assertIn("timing/fft256.clk20ns.sta.report.json", md)
        self.assertIn("Missing or rejected sources", md)

    def test_missing_sweep_candidate_preserves_expected_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            path = tmp / "measurements/schedule-sweep.json"
            data = json.loads(path.read_bytes())
            candidates = data["records"][0]["candidates"]
            candidates[:] = [
                row for row in candidates if row["name"] != "front-loaded growth"
            ]
            path.write_text(json.dumps(data), encoding="utf-8")

            md = ch.render_markdown(tmp)

        missing = md.split("## 7. Missing or rejected sources")[1].split("## 8.")[0]
        self.assertIn("front-loaded growth", missing)
        self.assertNotIn("all expected committed source records are present", missing)
        self.assertIn("6 of 9 sweep configurations lack RTL records", md)
        self.assertIn("7 of 9 lack amplitude-sweep records", md)
        self.assertNotIn("53.4264", md)

    def test_selected_sqnr_summary_uses_worst_available_observation(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            path = tmp / "measurements/fft256-candidate.json"
            data = json.loads(path.read_bytes())
            del data["records"][0]["recommended"]["model"]["sets"]["random50"]
            path.write_text(json.dumps(data), encoding="utf-8")

            md = ch.render_markdown(tmp)

        summary = md.split("## 2.")[0]
        sqnr = next(row for row in summary.splitlines() if row.startswith("| `sqnr-vs"))
        self.assertIn("65.6481 dB (`random50`)", sqnr)
        self.assertIn(
            "`measurements/schedule-sweep.json`#records[0].candidates[0]", sqnr
        )
        overflow = next(
            row for row in summary.splitlines() if row.startswith("| `overflow`")
        )
        self.assertIn("half bit/stage (0006 runner-up)", overflow)
        self.assertIn("records[0].runner_up.overflow_range", overflow)

    def test_missing_timing_and_synthesis_reports_leave_outcome_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            for rel in SOURCE_FILES:
                if rel.startswith(("timing/", "synth/")):
                    (tmp / rel).unlink()

            md = ch.render_markdown(tmp)

        power = next(
            row for row in md.splitlines() if row.startswith("| `(no spec row")
        )
        self.assertIn("pre-route synth leakage: missing", power)
        self.assertIn("pre-route STA power: missing", power)
        self.assertIn("50 MHz setup outcome unknown", md)
        self.assertNotIn("target unmet", md)
        self.assertNotIn("36 unconstrained", md)
        self.assertNotIn("engine_default", md)
        self.assertIn("No pre-route STA corner records available.", md)
        self.assertIn("| Extracted Fmax (MHz) | missing |", md)

    def test_postroute_table_marks_each_absent_source_missing(self):
        cases = (
            (ch.POSTROUTE_STA_SOURCE, "| `ss_100C_1v60` | missing | missing |"),
            (ch.PNR_SOURCE, "| Routed area | die missing / core missing"),
            (ch.DRC_SOURCE, "| Deck DRC | missing | Violation count `missing`"),
            (ch.LVS_SOURCE, "| LVS | missing | Power connectivity `missing`"),
            (
                ch.ERC_SOURCE,
                "| ERC | Connectivity `missing` | Top-level status (antenna) `missing`",
            ),
            (ch.SDF_SMOKE_SOURCE, "| SDF smoke | missing |"),
        )
        for source, missing_row in cases:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as d:
                tmp = Path(d)
                _copy_repo_sources(tmp)
                (tmp / source).unlink()
                md = ch.render_markdown(tmp)
                section = md.split("### 6.1 ")[1].split("### 6.2 ")[0]
                self.assertIn(missing_row, section)
                missing = md.split("### Missing sources")[1].split("## 8.")[0]
                paths = [
                    row.split("`")[1]
                    for row in missing.splitlines()
                    if row.startswith("| `")
                ]
                self.assertEqual(paths, [source])

    def test_postroute_table_follows_records_and_keeps_checks_scoped(self):
        # Deliberately disagree with the global-route estimates and exercise
        # zero slack, zero violations and a missing extracted hold field.
        sources = {
            ch.POSTROUTE_STA_SOURCE: {
                "constraints": {
                    "clock_period_ns": 23,
                    "propagated": False,
                    "io_delays": None,
                },
                "extraction": {
                    "engine": "test extractor",
                    "interconnect_corner": "test RC",
                },
                "corners": {
                    "ss_100C_1v60": {
                        "worst_setup_slack_ns": 0,
                        "worst_hold_slack_ns": -0.125,
                    },
                    "tt_025C_1v80": {
                        "worst_setup_slack_ns": -1.2345,
                        "estimate_worst_hold_slack_ns": 98765,
                    },
                    "ff_n40C_1v95": {
                        "worst_setup_slack_ns": 4,
                        "worst_hold_slack_ns": 0.25,
                    },
                },
            },
            ch.PNR_SOURCE: {
                "stage_reached": "route",
                "die_area_um2": 1234.5,
                "core_area_um2": 1001,
                "utilization_pct": 12.34,
                "route_drc_violation_count": 3,
                "antenna_violation_count": 0,
                "macros": [],
                "fmax_mhz": 98765,
                "worst_slack_ns": 98765,
            },
            ch.DRC_SOURCE: {"status": "violations", "violation_count": 7},
            ch.LVS_SOURCE: {
                "status": "mismatch",
                "power_connectivity": {"status": "mismatch"},
                "body_verification": {"status": "checked"},
            },
            ch.ERC_SOURCE: {"erc_status": "violations", "status": "clean"},
            ch.SDF_SMOKE_SOURCE: {
                "corner": "ff_n40C_1v95",
                "klt_verdict": "test smoke verdict",
            },
        }
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            for source, record in sources.items():
                path = tmp / source
                opener = gzip.open if path.suffix == ".gz" else open
                with opener(path, "wt", encoding="utf-8") as stream:
                    json.dump(record, stream)
            md = ch.render_markdown(tmp)

        section = md.split("### 6.1 ")[1].split("### 6.2 ")[0]
        for expected in (
            "Clock period 23 ns",
            "propagated clock `false`",
            "test extractor",
            "test RC",
            "| `ss_100C_1v60` | +0.0 | -0.125 |",
            "| `tt_025C_1v80` | -1.2345 | missing |",
            "| `ff_n40C_1v95` | +4.0 | +0.25 |",
            "die 1234.5 / core 1001 um^2",
            "Utilization (%) 12.34",
            "3 route DRC violations, 0 antenna net violations",
            "| Deck DRC | violations | Violation count `7`",
            "FEOL off, antenna and density unchecked",
            "| LVS | mismatch | Power connectivity `mismatch`, body verification `checked`",
            "| ERC | Connectivity `violations` | Top-level status (antenna) `clean`",
            "| SDF smoke | test smoke verdict | `ff_n40C_1v95`",
            "| Extracted Fmax (MHz) | missing",
            "| Post-route / activity-driven power (mW) | missing",
            *sources.keys(),
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, section)
        self.assertNotIn("98765", md)
        summary = md.split("## 2. ")[0]
        self.assertIn(
            "`ss_100C_1v60` meets setup, `tt_025C_1v80` misses setup", summary
        )
        self.assertIn("selected 256-pt, 16/16-bit schedule only", summary)

    def test_timing_and_power_summaries_follow_recorded_values(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            for rel in (
                "timing/fft256.sta.report.json",
                "timing/fft256.clk20ns.sta.report.json",
                "synth/fft256.clk20ns.synth.report.json",
            ):
                (tmp / rel).unlink()
            path = tmp / "timing/fft256.sta.all-corners.report.json"
            data = json.loads(path.read_bytes())
            data["clock_targets"]["clocks"][0]["period_ns"] = 40.0
            data["corners"] = [
                row for row in data["corners"] if row["corner"] == "ss_100C_1v60"
            ]
            corner = data["corners"][0]
            corner["constraint_completeness"]["unconstrained_endpoints"]["count"] = 7
            corner["estimated_power_mw"] = 0
            corner["power_basis"]["activity_source"] = "vcd"
            path.write_text(json.dumps(data), encoding="utf-8")
            path = tmp / "synth/fft256.synth.report.json"
            data = json.loads(path.read_bytes())
            data["leakage_power_nw"] = None
            path.write_text(json.dumps(data), encoding="utf-8")

            md = ch.render_markdown(tmp)

        self.assertIn("50 MHz setup outcome unknown", md)
        self.assertIn("40.000 ns", md)
        self.assertIn("-427.975", md)
        self.assertIn("| 7 |", md)
        self.assertIn("pre-route synth leakage: missing", md)
        self.assertIn(
            "pre-route STA power (activity=vcd, parasitics=estimate_only)", md
        )
        self.assertIn("| 0.000 |", md)
        self.assertNotIn("engine_default", md)

    def test_substituted_transform_size_is_rejected_and_cannot_fill_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            smoke_path = tmp / "measurements" / "fft256-smoke.json"
            data = json.loads(smoke_path.read_text(encoding="utf-8"))
            fft64_sha = _sha256_file(tmp / "rtl" / "params" / "fft64.params")
            for rec in data["records"]:
                rec["generator"]["parameter_file"] = "rtl/params/fft64.params"
                rec["generator"]["parameter_file_sha256"] = fft64_sha
                rec["model"]["stage_widths"] = [17, 18, 19, 20, 21, 22]
                for s in rec["vectors"]["sets"].values():
                    s["samples_per_frame"] = 64
                rec["sqnr_simulated"]["sets"]["random50"]["min_sqnr_db"] = 99.99
            smoke_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        self.assertTrue(
            any(
                "measurements/fft256-smoke.json" in r.source
                and "size" in r.reason.lower()
                for r in report.rejections
            ),
            report.rejections,
        )
        self.assertFalse(
            any(
                e.source_path == "measurements/fft256-smoke.json"
                for e in report.model_entries
                if e.config == SELECTED_256
            )
        )
        self.assertFalse(
            any(
                e.source_path == "measurements/fft256-smoke.json"
                for e in report.rtl_entries
                if e.config == SELECTED_256
            )
        )
        self.assertNotIn("99.99", md)
        self.assertIn("measurements/fft256-smoke.json", md)

    def test_substituted_model_sizes_transform_size_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            ms_path = tmp / "measurements" / "model-sizes.json"
            data = json.loads(ms_path.read_text(encoding="utf-8"))
            data["records"][0]["size"] = 256
            data["records"][0]["sets"]["random50"]["min_sqnr_db"] = 88.8888
            ms_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        self.assertTrue(
            any(
                "measurements/model-sizes.json" in r.source
                and "size" in r.reason.lower()
                for r in report.rejections
            ),
            report.rejections,
        )
        self.assertNotIn("88.8888", md)
        self.assertFalse(any(e.config.size == 64 for e in report.model_entries))

    def test_substituted_scaling_schedule_is_rejected_and_cannot_fill_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            cand_path = tmp / "measurements" / "fft256-candidate.json"
            data = json.loads(cand_path.read_text(encoding="utf-8"))
            data["records"][0]["recommended"]["stage_widths"] = [
                17,
                17,
                18,
                18,
                19,
                19,
                20,
                20,
            ]
            data["records"][0]["recommended"]["model"]["sets"]["random50"][
                "min_sqnr_db"
            ] = 98.7654
            cand_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            ovf_path = tmp / "measurements" / "overflow-range.json"
            ovf = json.loads(ovf_path.read_text(encoding="utf-8"))
            ovf["records"][0]["stage_widths"] = [17, 17, 18, 18, 19, 19, 20, 20]
            ovf_path.write_text(json.dumps(ovf, indent=2) + "\n", encoding="utf-8")

            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        self.assertTrue(
            any(
                "measurements/fft256-candidate.json" in r.source
                and "stage_widths" in r.reason
                for r in report.rejections
            ),
            report.rejections,
        )
        self.assertTrue(
            any(
                "measurements/overflow-range.json" in r.source
                and "stage_widths" in r.reason
                for r in report.rejections
            ),
            report.rejections,
        )
        self.assertNotIn("98.7654", md)
        self.assertFalse(
            any(
                e.source_path == "measurements/fft256-candidate.json"
                and e.config == SELECTED_256
                for e in report.model_entries
            )
        )
        self.assertFalse(
            any(
                e.source_path == "measurements/overflow-range.json"
                and "records[0]" in e.locator
                for e in report.overflow_range_entries
            )
        )

    def test_substituted_runner_up_cannot_populate_selected_configuration(self):
        for fields, reason in (
            (("stage_widths", "width_sum"), "stage_widths"),
            (("stage_widths", "width_sum", "row"), "parameter file definition"),
        ):
            with self.subTest(fields=fields), tempfile.TemporaryDirectory() as d:
                tmp = Path(d)
                _copy_repo_sources(tmp)
                cand_path = tmp / "measurements/fft256-candidate.json"
                data = json.loads(cand_path.read_text(encoding="utf-8"))
                record = data["records"][0]
                for field in fields:
                    record["runner_up"][field] = record["recommended"][field]
                cand_path.write_text(json.dumps(data), encoding="utf-8")
                report = ch.build_characterization(tmp)
                md = ch.render_markdown(tmp)

                source = "measurements/fft256-candidate.json#records[0].runner_up"
                self.assertTrue(
                    any(
                        r.source.startswith(source) and reason in r.reason
                        for r in report.rejections
                    ),
                    report.rejections,
                )
                for entries in (
                    report.model_entries,
                    report.rtl_entries,
                    report.overflow_range_entries,
                ):
                    self.assertFalse(
                        any(
                            e.config == SELECTED_256
                            and f"{e.source_path}#{e.locator}".startswith(source)
                            for e in entries
                        )
                    )
                self.assertFalse(
                    any(
                        e.label == "candidate runner_up synth"
                        for e in report.synth_entries
                    )
                )
                self.assertIn(source, md)
                self.assertNotIn("512/512", md)
                self.assertIn(".rtl_vs_model.controls[1]", md)

    def test_tampered_parameter_file_hash_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            params_path = tmp / "rtl" / "params" / "fft256.candidate.params"
            params_path.write_text(
                params_path.read_text(encoding="utf-8").replace(
                    "stage_widths=17,18,19,20,21,22,23,24",
                    "stage_widths=17,17,18,18,19,19,20,20",
                ),
                encoding="utf-8",
            )

            report = ch.build_characterization(tmp)

        self.assertTrue(
            any(
                "rtl/params/fft256.candidate.params" in r.reason
                and "sha256" in r.reason.lower()
                for r in report.rejections
            ),
            report.rejections,
        )
        self.assertFalse(
            any(
                e.source_path == "measurements/fft256-candidate.json"
                and e.config == SELECTED_256
                for e in report.model_entries
            )
        )

    def test_schedule_sweep_wrong_stage_count_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            sw_path = tmp / "measurements" / "schedule-sweep.json"
            data = json.loads(sw_path.read_text(encoding="utf-8"))
            data["records"][0]["candidates"][0]["stage_widths"] = [
                17,
                18,
                19,
                20,
                21,
                22,
            ]
            data["records"][0]["candidates"][0]["sets"]["random50"]["min_sqnr_db"] = (
                91.1111
            )
            sw_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        self.assertTrue(
            any(
                "measurements/schedule-sweep.json" in r.source
                and "stage_widths" in r.reason
                for r in report.rejections
            ),
            report.rejections,
        )
        self.assertNotIn("91.1111", md)

    def test_schedule_sweep_rejects_substituted_named_configurations(self):
        rel = "measurements/schedule-sweep.json"
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            path = tmp / rel
            data = json.loads(path.read_bytes())
            rows = data["records"][0]["candidates"]
            for field in ("stage_widths", "width_sum"):
                rows[6][field] = rows[0][field]
            rows[7]["twiddle_width"] = rows[0]["twiddle_width"]
            rows[8]["name"] = "unrecognized schedule"
            path.write_text(json.dumps(data), encoding="utf-8")

            report = ch.build_characterization(tmp)
            for index, mismatch in (
                (6, "stage_widths"),
                (7, "twiddle_width"),
                (8, "unrecognized schedule"),
            ):
                with self.subTest(index=index):
                    locator = f"records[0].candidates[{index}]"
                    self.assertTrue(
                        any(
                            r.source.startswith(f"{rel}#{locator}")
                            and mismatch in r.reason
                            for r in report.rejections
                        ),
                        report.rejections,
                    )
                    self.assertFalse(
                        any(
                            e.source_path == rel and e.locator.startswith(locator)
                            for e in report.model_entries
                        )
                    )
            selected = [
                e.worst_sqnr.value
                for e in report.model_entries
                if e.source_path == rel and e.config == SELECTED_256
            ]
            self.assertEqual(selected, [65.6481])

            rows[6]["name"] = rows[0]["name"]
            path.write_text(json.dumps(data), encoding="utf-8")
            report = ch.build_characterization(tmp)
            self.assertEqual(
                sum("duplicate sweep row" in r.reason for r in report.rejections), 2
            )
            self.assertFalse(
                any(
                    e.source_path == rel and e.config == SELECTED_256
                    for e in report.model_entries
                )
            )

    def test_check_config_match_rejects_mismatched_dimensions(self):
        self.assertIsNone(
            ch.check_config_match(SELECTED_256, SELECTED_256, "test-source")
        )
        size_err = ch.check_config_match(
            ch.ConfigKey(64, 16, 16, (17, 18, 19, 20, 21, 22), 16),
            SELECTED_256,
            "measurements/substituted.json#records[0]",
        )
        self.assertIsNotNone(size_err)
        self.assertIn("measurements/substituted.json#records[0]", size_err)
        self.assertIn("size", size_err)

        sched_err = ch.check_config_match(
            RUNNER_UP_256,
            SELECTED_256,
            "measurements/substituted.json#records[0]",
        )
        self.assertIsNotNone(sched_err)
        self.assertIn("measurements/substituted.json#records[0]", sched_err)
        self.assertIn("stage_widths", sched_err)

    def test_removing_width_and_size_records_reopens_their_gaps(self):
        def gaps(md):
            rows = md.split("## 2. Parameter-file authentication")[0].splitlines()
            size = next(line for line in rows if line.startswith("| `fft-size`"))
            width = next(
                line for line in rows if line.startswith("| `input-output-width`")
            )
            return size, width, md.split("## 8. Remaining gaps")[1]

        size, width, tail = gaps(ch.render_markdown(ROOT))
        self.assertIn("missing bit-exact RTL sizes: [1024]", size)
        self.assertNotIn("record at 256 points", width + tail)

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            (tmp / "measurements/rtl-exact.json").unlink()
            size, width, tail = gaps(ch.render_markdown(tmp))
            self.assertIn("missing bit-exact RTL sizes: [64, 1024]", size)
            for text in (width, tail):
                self.assertIn(
                    "12/12-bit fallback (>= 40 dB) has no bit-exact RTL record", text
                )
                self.assertIn(
                    "18/18-bit stretch (>= 70 dB) has no bit-exact RTL record", text
                )

            source = tmp / "measurements/model-sizes.json"
            data = json.loads(source.read_text(encoding="utf-8"))
            data["records"] = [r for r in data["records"] if r["size"] != 256]
            source.write_text(json.dumps(data), encoding="utf-8")
            md = ch.render_markdown(tmp)
            _, width, tail = gaps(md)
            for text in (width, tail):
                self.assertIn("has no model or bit-exact RTL record", text)
            self.assertIn("12-bit unmeasured; 18-bit unmeasured", md)

    def test_rtl_record_with_a_mismatch_or_wrong_width_does_not_close_a_gap(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            source = tmp / "measurements/rtl-exact.json"
            data = json.loads(source.read_text(encoding="utf-8"))
            by_width = {r["output_width"]: r for r in data["records"]}
            by_width[12].update(bit_exact=False, mismatches=1, first_mismatch="x")
            by_width[18]["output_width"] = 16
            source.write_text(json.dumps(data), encoding="utf-8")
            report = ch.build_characterization(tmp)
            md = ch.render_markdown(tmp)

        self.assertEqual(len(report.rejections), 1)
        self.assertIn("output_width 16 != expected 18", report.rejections[0].reason)
        self.assertIn("FAIL (first mismatch: x)", md)
        for width in ("12/12-bit fallback (>= 40 dB)", "18/18-bit stretch (>= 70 dB)"):
            self.assertIn(f"{width} has no bit-exact RTL record", md)

    def test_absent_widths_pass_for_model_records_but_not_for_rtl(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            for rel in ("measurements/model-sizes.json", "measurements/rtl-exact.json"):
                source = tmp / rel
                data = json.loads(source.read_text(encoding="utf-8"))
                data["records"][0].pop("input_width", None)
                data["records"][0].pop("output_width", None)
                source.write_text(json.dumps(data), encoding="utf-8")
            report = ch.build_characterization(tmp)

        self.assertEqual(len(report.rejections), 1, report.rejections)
        self.assertIn(
            "measurements/rtl-exact.json#records[0]", report.rejections[0].source
        )
        self.assertIn("input_width None", report.rejections[0].reason)
        self.assertIn("output_width None", report.rejections[0].reason)
        self.assertTrue(
            any(
                e.source_path == "measurements/model-sizes.json"
                and "records[0]" in e.locator
                for e in report.model_entries
            )
        )

    def test_removed_records_do_not_leak_hardcoded_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _copy_repo_sources(tmp)
            for rel in (
                "measurements/overflow-range.json",
                "measurements/fft256-candidate.json",
                "measurements/model-sizes.json",
                "timing/fft256.sta.report.json",
                "timing/fft256.sta.all-corners.report.json",
                "timing/fft256.clk20ns.sta.report.json",
            ):
                (tmp / rel).unlink()

            md = ch.render_markdown(tmp)

        section_1_to_8 = md.split("## 2. Parameter-file authentication")[0]
        section_8 = md.split("## 8. Remaining gaps")[1]
        for leaked in ("70.7297", "59.6648", "512/512", "-427.975", "-427.967"):
            self.assertNotIn(leaked, md)
        self.assertNotIn("0.92", section_1_to_8)
        self.assertNotIn("0.92", section_8)
        self.assertIn("amplitude sweep MISSING", md)
        self.assertIn("expected source missing or rejected", md)


if __name__ == "__main__":
    unittest.main()
