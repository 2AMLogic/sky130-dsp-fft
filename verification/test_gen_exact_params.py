"""Icarus regressions for GEN_EXACT_PARAMS.

Run from the repo root with python -m unittest verification.test_gen_exact_params.
"""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from verification import test_gen_exact as exact


class FileParams(unittest.TestCase):
    def setUp(self):
        # Record paths are relative to the repository root.
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(dir=exact.HERE)))
        self.source = directory / "fft64.params"
        self.record = directory / "rtl-exact.json"
        self.original = (exact.ROOT / "rtl/params/fft64.params").read_bytes()
        self.source.write_bytes(self.original)
        self.enterContext(patch.multiple(
            exact, PARAMS_FILE=str(self.source), RECORD=str(self.record)))
        # One frame per random seed keeps the record runs short.
        self.enterContext(patch.object(exact.vectors, "FRAMES_PER_SET", 10))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def check_record(self, raw):
        # Inspect the actual top compiled by Icarus, even when the model and
        # RTL would agree on a different configuration.
        run_bench = exact.run_bench
        digest = hashlib.sha256(raw).hexdigest()

        def inspect_top(directory, *args, **kwargs):
            top = (Path(directory) / "fft64.v").read_text()
            self.assertIn("output reg signed [15:0] out_re", top)
            self.assertIn(digest, top)
            return run_bench(directory, *args, **kwargs)

        with patch.object(exact, "run_bench", inspect_top):
            exact.main()
        record, = json.loads(self.record.read_text())["records"]
        self.assertTrue(record["bit_exact"])
        self.assertEqual(record["output_width"], 16)
        self.assertEqual(record["parameter_file_sha256"], digest)

    def test_file_changes_during_stimulus(self):
        generate_frames = exact.vectors.generate_frames
        changed = self.original.replace(b"output_width=16", b"output_width=12")
        self.assertNotEqual(changed, self.original)

        def change_width(*args, **kwargs):
            self.source.write_bytes(changed)
            return generate_frames(*args, **kwargs)

        with patch.object(exact.vectors, "generate_frames", change_width):
            self.check_record(self.original)

    def test_crlf_hash(self):
        raw = self.original.replace(b"\n", b"\r\n")
        self.source.write_bytes(raw)
        self.check_record(raw)

    def test_file_changes_after_capture(self):
        run_bench = exact.run_bench
        changed = self.original.replace(b"pipeline=1", b"pipeline=2")
        self.assertNotEqual(changed, self.original)

        def change_pipeline(*args, **kwargs):
            samples = run_bench(*args, **kwargs)
            self.source.write_bytes(changed)
            return samples

        with patch.multiple(exact, RECORD=None, run_bench=change_pipeline):
            exact.main()
        label = "size=64 order=natural pipeline=1"
        result, summary = self.output.getvalue().splitlines()[-2:]
        self.assertIn(label, result)
        self.assertIn(label, summary)

    def test_wrong_model_width_cannot_write_a_record(self):
        with patch.object(exact, "MODEL_OUTPUT_WIDTH", "12"):
            with self.assertRaisesRegex(SystemExit, "a negative control writes no record"):
                exact.main()
        self.assertFalse(self.record.exists())
