# SPDX-License-Identifier: Apache-2.0
"""Per-file emission hashes of every parameter file, for the regression in
test_gen.py (Baseline).

    PYTHONPATH=<checkout whose generator is recorded> \\
        python3 rtl/gen/tests/record_baseline.py rtl/params > baseline.json

The generator is whichever `rtl.gen` PYTHONPATH resolves (a script's own
directory is on sys.path, not the tree it sits in), so one copy of this file
records any commit. Each parameter file is emitted with `pipeline`
overridden to 0..4 and with `stall` as committed and overridden to 0; the
key is "<file> pipeline=<p> stall=<s>" and the value maps each emitted file
name to the sha256 of its text. The header of each emitted file carries the
sha256 of the parameter text it was generated from, as the CLI's does.
"""
import hashlib
import json
import os
import re
import sys

PIPELINES = (0, 1, 2, 3, 4)


def bodies(params_dir):
    """{key: parameter text} for every file of `params_dir` and override."""
    out = {}
    for name in sorted(os.listdir(params_dir)):
        if not name.endswith(".params"):
            continue
        with open(os.path.join(params_dir, name)) as f:
            text = f.read()
        committed = re.search(r"(?m)^stall=(\d+)", text).group(1)
        for pipeline in PIPELINES:
            for stall in sorted({committed, "0"}, reverse=True):
                body, n = re.subn(r"(?m)^pipeline=\d+", "pipeline=%d" % pipeline, text)
                body, m = re.subn(r"(?m)^stall=\d+", "stall=" + stall, body)
                assert (n, m) == (1, 1), name
                out["%s pipeline=%d stall=%s" % (name, pipeline, stall)] = body
    return out


def file_hashes(params_text):
    """{emitted file name: sha256 of its text} for one parameter text."""
    from rtl.gen import params as P
    from rtl.gen.emit import generate

    sha = hashlib.sha256(params_text.encode()).hexdigest()
    files = generate(dict(P.parse_params(params_text), _sha256=sha))
    return {name: hashlib.sha256(text.encode()).hexdigest()
            for name, text in sorted(files.items())}


if __name__ == "__main__":
    json.dump({key: file_hashes(body) for key, body in bodies(sys.argv[1]).items()},
              sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
