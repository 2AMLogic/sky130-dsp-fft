"""Read-only generator for the reproducible FFT characterization evidence table.

Connects `spec/fft-rows.json` to the committed accuracy, overflow, synthesis,
timing and physical verification records without rewriting any source file or
launching RTL, synthesis or physical runs.

CLI (from the repository root):
    python3 -m sim.characterization
    python3 -m sim.characterization --write measurements/fft-characterization.md
    python3 -m sim.characterization --check
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from typing import Any

from rtl.gen import params as generator_params
from sim.records import sqnr_thresholds
from sim.schedule_candidates import CANDIDATES

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = Path("measurements") / "fft-characterization.md"
SCHEDULE_SWEEP_SOURCE = "measurements/schedule-sweep.json"
CANDIDATE_SOURCE = "measurements/fft256-candidate.json"
RTL_EXACT_SOURCE = "measurements/rtl-exact.json"
POSTROUTE_STA_SOURCE = "layout/postroute/evidence.json"
PNR_SOURCE = "layout/out/pnr_response.json"
DRC_SOURCE = "layout/drc-report.json"
LVS_SOURCE = "lvs/fft256_stream.lvs.report.json.gz"
ERC_SOURCE = "erc/fft256_stream.erc.report.json.gz"
SDF_SMOKE_SOURCE = "layout/postroute/smoke.json"
# The spec's non-target sample widths, each recorded at the 256-point size.
OTHER_WIDTHS: tuple[tuple[int, str], ...] = ((12, "fallback"), (18, "stretch"))
SPEC_VECTOR_SETS: tuple[str, ...] = ("random50", "random70", "tone50", "tone90")
SIGNOFF_CORNERS: tuple[str, ...] = ("ss_100C_1v60", "tt_025C_1v80", "ff_n40C_1v95")
TARGET_CLOCK_PERIOD_NS = 20.0
CORE_SPEC_ROW_IDS: tuple[str, ...] = (
    "fft-size",
    "input-output-width",
    "internal-growth-and-scaling",
    "sqnr-vs-double-precision",
    "overflow",
)
PHYSICAL_SPEC_ROW_IDS: tuple[str, ...] = (
    "clock",
    "area-budget",
    "storage",
    "signoff",
)

MODEL_SQNR_REF = (
    "`sim.reference.reference_fft` (IEEE double-precision forward natural-order "
    "unscaled FFT); model output scaled by `2^total_shift`; min frame-wise "
    "`10*log10(sum|X_ref|^2 / sum|X_cand - X_ref|^2)`"
)
RTL_EXACT_REF = (
    "Icarus Verilog RTL vs `fixedpoint_model r22sdf v1`, zero tolerance "
    "(exact integer sample equality)"
)

_SUPERSESSION_ROW_RE = re.compile(
    r"^\|\s*`([^`]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|\s*`([0-9a-f]{64})`\s*\|$"
)
_RUNNER_UP_PARAMS_RE = re.compile(
    r"(?P<base>\S+) with the stage_widths line replaced by "
    r"stage_widths=(?P<widths>[0-9]+(?:,[0-9]+)*) "
    r"\(twiddle_width unchanged at (?P<twiddle>[0-9]+)\)"
)
_RTL_FAILURE_CONTROL_RE = re.compile(
    r"(?P<row>[^()]+) \((?P<widths>[0-9]+(?:,[0-9]+)*); [^)]*\): "
    r"FAIL, dut = [0-9]+x model = 2\^(?P<exponent>[0-9]+)"
)


@dataclass(frozen=True)
class ConfigKey:
    size: int | None
    input_width: int | None
    output_width: int | None
    stage_widths: tuple[int, ...] | None
    twiddle_width: int | None

    def sort_key(self) -> tuple:
        return (
            self.size if self.size is not None else -1,
            self.input_width if self.input_width is not None else -1,
            self.output_width if self.output_width is not None else -1,
            self.stage_widths if self.stage_widths is not None else (),
            self.twiddle_width if self.twiddle_width is not None else -1,
        )

    def format_size(self) -> str:
        return str(self.size) if self.size is not None else "unknown"

    def format_widths(self) -> str:
        iw = str(self.input_width) if self.input_width is not None else "unknown"
        ow = str(self.output_width) if self.output_width is not None else "unknown"
        return f"{iw}/{ow}"

    def format_schedule(self) -> str:
        if self.stage_widths is None:
            return "unknown"
        return ",".join(str(w) for w in self.stage_widths)

    def format_twiddle(self) -> str:
        return str(self.twiddle_width) if self.twiddle_width is not None else "unknown"

    def summary(self) -> str:
        return (
            f"size={self.format_size()}, width={self.format_widths()}b, "
            f"stage_widths=[{self.format_schedule()}], tw={self.format_twiddle()}"
        )


SELECTED_256_CONFIG = ConfigKey(
    size=256,
    input_width=16,
    output_width=16,
    stage_widths=(17, 18, 19, 20, 21, 22, 23, 24),
    twiddle_width=16,
)
SWEEP_CONFIGS_BY_NAME = {
    candidate["name"]: replace(
        SELECTED_256_CONFIG,
        stage_widths=candidate["stage_widths"],
        twiddle_width=candidate["twiddle_width"],
    )
    for candidate in CANDIDATES
}
EXPECTED_BASELINE_CONFIGS: tuple[tuple[ConfigKey, str], ...] = (
    (
        ConfigKey(64, 16, 16, (17, 18, 19, 20, 21, 22), 16),
        "placeholder (64-pt, 1 bit/stage)",
    ),
    (
        SELECTED_256_CONFIG,
        "selected (0006, 256-pt, 1 bit/stage)",
    ),
    (
        ConfigKey(1024, 16, 16, (17, 18, 19, 20, 21, 22, 23, 24, 25, 26), 16),
        "placeholder (1024-pt, 1 bit/stage)",
    ),
)


@dataclass(frozen=True)
class SqnrValue:
    kind: str
    value: float | None
    decimals: int = 4

    def format(self, with_unit: bool = False) -> str:
        if self.kind == "missing":
            return "missing"
        if self.kind == "exact_inf":
            return "+inf dB (exact)" if with_unit else "+inf (exact)"
        assert self.value is not None
        text = f"{self.value:.{self.decimals}f}"
        return f"{text} dB" if with_unit else text

    def numeric_for_min(self) -> float | None:
        if self.kind == "missing":
            return None
        if self.kind == "exact_inf":
            return math.inf
        return self.value


@dataclass(frozen=True)
class SetScore:
    sqnr: SqnrValue
    overflow_components: int | None

    def format_cell(self) -> str:
        sq = self.sqnr.format(with_unit=False)
        ovf = (
            "missing"
            if self.overflow_components is None
            else str(self.overflow_components)
        )
        return f"{sq} / {ovf}"


@dataclass(frozen=True)
class ParamAuth:
    path: str
    recorded_sha256: str
    status: str
    current_sha256: str | None
    params: dict[str, Any] | None
    note: str


@dataclass(frozen=True)
class ModelEntry:
    config: ConfigKey
    schedule_label: str
    source_path: str
    locator: str
    date_utc: str
    design_revision: str
    recorded_param_file: str
    recorded_param_sha256: str
    param_auth_status: str
    frames_per_set: int | None
    sets: dict[str, SetScore]
    worst_sqnr: SqnrValue
    worst_set: str
    input_complete: bool
    missing_sets: tuple[str, ...]
    input_coverage_label: str
    overflow_total_text: str
    proposed_threshold_db: float | None
    meets_proposed_threshold: bool | None
    corner: str = "N/A"
    evidence_stage: str = "model"
    notes: str = ""


@dataclass(frozen=True)
class RtlEntry:
    config: ConfigKey
    schedule_label: str
    source_path: str
    locator: str
    date_utc: str
    design_revision: str
    recorded_param_file: str
    recorded_param_sha256: str
    param_auth_status: str
    input_set_desc: str
    samples: int | None
    mismatches: int | None
    bit_exact: bool | None
    first_valid_cycle: int | None
    corner: str = "N/A"
    evidence_stage: str = "rtl"
    status_note: str = ""

    def format_counts(self) -> str:
        mismatches = "missing" if self.mismatches is None else str(self.mismatches)
        samples = "missing" if self.samples is None else str(self.samples)
        return f"{mismatches}/{samples}"

    def failure_summary(self) -> str:
        counts = (
            "sample and mismatch counts unrecorded"
            if self.samples is None and self.mismatches is None
            else f"`{self.format_counts()}`"
        )
        return f"{self.schedule_label} RTL FAIL ({counts}; {self.design_revision})"


@dataclass(frozen=True)
class OverflowRangeEntry:
    config: ConfigKey
    schedule_label: str
    source_path: str
    locator: str
    date_utc: str
    design_revision: str
    recorded_param_file: str
    recorded_param_sha256: str
    param_auth_status: str
    sweep_desc: str
    random_max_no_overflow: float | None
    random_first_overflow: float | None
    random_first_stage: str | None
    random_bound: str | None
    random_seeds_desc: str
    tone_max_no_overflow: float | None
    tone_first_overflow: float | None
    tone_first_stage: str | None
    tone_bound: str | None
    tone_stimulus_desc: str
    corner: str = "N/A"
    evidence_stage: str = "model (amplitude sweep)"
    notes: str = ""


@dataclass(frozen=True)
class SynthEntry:
    label: str
    top: str
    config: ConfigKey | None
    source_path: str
    locator: str
    design_revision: str
    corner: str
    clock_target: str
    instance_count: int | None
    area_um2: float | None
    sequential_area_um2: float | None
    macro_count: int | None
    leakage_power_nw: float | None
    evidence_stage: str = "pre-route synth"
    notes: str = ""


@dataclass(frozen=True)
class StaCornerEntry:
    report_label: str
    source_path: str
    locator: str
    design_revision: str
    netlist_path: str
    top: str
    corner: str
    binding_signoff: bool
    timing_status: str
    worst_slack_ns: float | None
    worst_hold_slack_ns: float | None
    fmax_mhz: float | None
    estimated_power_mw: float | None
    power_basis: str
    setup_violations: int | None
    hold_violations: int | None
    clock_mode: str
    clock_period_ns: float | None
    geometry_source: str
    spef_path: str | None
    unconstrained_endpoints: int | None
    evidence_stage: str = "pre-route sta"


@dataclass(frozen=True)
class PostRouteEvidence:
    """Physical measurements for the selected fft256_stream implementation."""

    setup_hold_ns: dict[str, tuple[float | None, float | None]]
    constraints: dict[str, Any]
    extraction_engine: str
    interconnect_corner: str
    route_stage: str
    die_area_um2: float | None
    core_area_um2: float | None
    utilization_pct: float | None
    route_drc_count: int | None
    antenna_count: int | None
    macro_count: int | None
    drc_status: str
    drc_count: int | None
    lvs_status: str
    power_connectivity: str
    body_verification: str
    erc_status: str
    antenna_status: str
    smoke_corner: str
    smoke_verdict: str


@dataclass(frozen=True)
class MissingSource:
    path: str
    role: str


@dataclass(frozen=True)
class RejectedRecord:
    source: str
    intended: str
    observed: str
    reason: str


@dataclass(frozen=True)
class CharacterizationReport:
    spec_status: str
    spec_source_file: str
    spec_source_hash: str
    spec_rows: dict[str, dict[str, str]]
    manifest_item8_cited: bool
    param_auths: list[ParamAuth]
    uncommitted_params: list[tuple[str, str, ConfigKey, str]]
    model_entries: list[ModelEntry]
    rtl_entries: list[RtlEntry]
    overflow_range_entries: list[OverflowRangeEntry]
    synth_entries: list[SynthEntry]
    sta_entries: list[StaCornerEntry]
    postroute: PostRouteEvidence
    missing_sources: list[MissingSource]
    rejections: list[RejectedRecord]


def parse_sqnr(raw: Any, decimals: int = 4) -> SqnrValue:
    if raw is None or isinstance(raw, bool):
        return SqnrValue("missing", None, decimals)
    if isinstance(raw, str):
        if raw.strip().lower() in ("inf", "+inf"):
            return SqnrValue("exact_inf", math.inf, decimals)
        return SqnrValue("missing", None, decimals)
    if isinstance(raw, (int, float)):
        val = float(raw)
        if math.isinf(val):
            return (
                SqnrValue("exact_inf", math.inf, decimals)
                if val > 0
                else SqnrValue("missing", None, decimals)
            )
        if math.isnan(val):
            return SqnrValue("missing", None, decimals)
        return SqnrValue("finite", val, decimals)
    return SqnrValue("missing", None, decimals)


def _parse_int(raw: Any) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else None


def _parse_float(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    return None if (math.isnan(val) or math.isinf(val)) else val


def _short_sha(sha: str | None) -> str:
    return sha.removeprefix("sha256:")[:12] if sha else "unknown"


def _format_revision(gen: dict[str, Any] | None) -> str:
    if not gen:
        return "unknown"
    head, gcommit = gen.get("repo_head"), gen.get("generator_last_commit")
    if head and gcommit:
        return f"repo `{head[:12]}`, gen `{gcommit[:12]}`"
    if head:
        return f"repo `{head[:12]}`"
    if gcommit:
        return f"gen `{gcommit[:12]}`"
    return "unknown"


def _expected_stages_for_size(size: int) -> int | None:
    if size < 4:
        return None
    k = generator_params.log4(size)
    return 2 * k if 4**k == size else None


def check_config_match(
    observed: ConfigKey, intended: ConfigKey, source: str
) -> str | None:
    diffs: list[str] = []
    checks = (
        ("size", observed.size, intended.size),
        ("input_width", observed.input_width, intended.input_width),
        ("output_width", observed.output_width, intended.output_width),
        (
            "stage_widths",
            list(observed.stage_widths) if observed.stage_widths is not None else None,
            list(intended.stage_widths) if intended.stage_widths is not None else None,
        ),
        ("twiddle_width", observed.twiddle_width, intended.twiddle_width),
    )
    for field, obs_val, exp_val in checks:
        if exp_val is not None and obs_val != exp_val:
            diffs.append(f"{field} {obs_val!r} != expected {exp_val!r}")
    if not diffs:
        return None
    return f"{source}: configuration mismatch ({'; '.join(diffs)})"


def parse_0006_hash_mapping(
    root: Path, missing_sources: list[MissingSource]
) -> dict[tuple[str, str], str]:
    rel = "spec/decisions/0006-growth-schedule.md"
    path = root / rel
    if not path.is_file():
        missing_sources.append(
            MissingSource(rel, "comment-only parameter-file sha256 mapping (#276)")
        )
        return {}
    mapping: dict[tuple[str, str], str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _SUPERSESSION_ROW_RE.match(line.strip())
        if m:
            file_rel, old_sha, new_sha = m.groups()
            mapping[(file_rel, old_sha)] = new_sha
    return mapping


def authenticate_param_file(
    root: Path,
    rel_path: str,
    recorded_sha256: str,
    hash_map: dict[tuple[str, str], str],
    cache: dict[tuple[str, str], ParamAuth],
) -> ParamAuth:
    key = (rel_path, recorded_sha256)
    if key in cache:
        return cache[key]
    full = root / rel_path
    if not full.is_file():
        auth = ParamAuth(
            rel_path,
            recorded_sha256,
            "missing",
            None,
            None,
            f"parameter file `{rel_path}` missing on disk",
        )
        cache[key] = auth
        return auth
    raw_sha = hashlib.sha256(full.read_bytes()).hexdigest()
    try:
        loaded = generator_params.load_params(str(full))
    except generator_params.ParamError as exc:
        auth = ParamAuth(
            rel_path,
            recorded_sha256,
            "invalid",
            raw_sha,
            None,
            f"parameter file `{rel_path}` failed generator validation: {exc}",
        )
        cache[key] = auth
        return auth
    if raw_sha == recorded_sha256:
        auth = ParamAuth(
            rel_path,
            recorded_sha256,
            "authenticated_direct",
            raw_sha,
            loaded,
            "direct sha256 match",
        )
    elif hash_map.get((rel_path, recorded_sha256)) == raw_sha:
        auth = ParamAuth(
            rel_path,
            recorded_sha256,
            "authenticated_0006_comment_only",
            raw_sha,
            loaded,
            "authenticated via 0006 #276 comment-only sha256 mapping",
        )
    else:
        auth = ParamAuth(
            rel_path,
            recorded_sha256,
            "hash_mismatch",
            raw_sha,
            None,
            f"parameter file `{rel_path}` sha256 `{raw_sha[:12]}` does not match "
            f"recorded `{recorded_sha256[:12]}` or 0006 #276 mapping",
        )
    cache[key] = auth
    return auth


def _config_from_params(p: dict[str, Any]) -> ConfigKey:
    return ConfigKey(
        size=int(p["size"]),
        input_width=int(p["input_width"]),
        output_width=int(p["output_width"]),
        stage_widths=tuple(int(w) for w in p["stage_widths"]),
        twiddle_width=int(p["twiddle_width"]),
    )


def _score_sets(
    raw_sets: dict[str, Any] | None,
    decimals: int,
    frames_per_set: int | None,
) -> tuple[dict[str, SetScore], SqnrValue, str, bool, tuple[str, ...], str, str]:
    raw_sets = raw_sets if isinstance(raw_sets, dict) else {}
    parsed: dict[str, SetScore] = {}
    for name in SPEC_VECTOR_SETS:
        entry = raw_sets.get(name)
        if isinstance(entry, dict):
            sq = parse_sqnr(entry.get("min_sqnr_db"), decimals=decimals)
            ovf = _parse_int(entry.get("overflow_components"))
        else:
            sq = SqnrValue("missing", None, decimals)
            ovf = None
        parsed[name] = SetScore(sq, ovf)

    missing_sqnr = [s for s in SPEC_VECTOR_SETS if parsed[s].sqnr.kind == "missing"]
    missing_ovf = [s for s in SPEC_VECTOR_SETS if parsed[s].overflow_components is None]
    missing_any = tuple(
        s for s in SPEC_VECTOR_SETS if s in missing_sqnr or s in missing_ovf
    )
    present_spec_sqnr = len(SPEC_VECTOR_SETS) - len(missing_sqnr)
    input_complete = not missing_any
    frames_suffix = (
        f", {frames_per_set} frames/set" if frames_per_set is not None else ""
    )
    if input_complete:
        coverage_label = f"complete ({len(SPEC_VECTOR_SETS)}/{len(SPEC_VECTOR_SETS)} spec sets{frames_suffix})"
    else:
        coverage_label = (
            f"incomplete ({present_spec_sqnr}/{len(SPEC_VECTOR_SETS)} spec sets{frames_suffix}; "
            f"missing: {', '.join(missing_any)})"
        )

    candidates = [
        (name, parsed[name].sqnr)
        for name in SPEC_VECTOR_SETS
        if parsed[name].sqnr.numeric_for_min() is not None
    ]
    if not candidates:
        worst_sqnr = SqnrValue("missing", None, decimals)
        worst_set = "none"
    else:
        min_val = min(sq.numeric_for_min() for _, sq in candidates)
        assert min_val is not None
        worst_set = ", ".join(
            name for name, sq in candidates if sq.numeric_for_min() == min_val
        )
        worst_sqnr = (
            SqnrValue("exact_inf", math.inf, decimals)
            if math.isinf(min_val)
            else SqnrValue("finite", min_val, decimals)
        )

    ovf_present = [
        parsed[s].overflow_components
        for s in SPEC_VECTOR_SETS
        if parsed[s].overflow_components is not None
    ]
    if len(ovf_present) == len(SPEC_VECTOR_SETS):
        overflow_total_text = str(sum(ovf_present))
    elif not ovf_present:
        overflow_total_text = "missing"
    else:
        overflow_total_text = (
            f"partial ({sum(ovf_present)} over {len(ovf_present)}/{len(SPEC_VECTOR_SETS)} sets; "
            f"missing: {', '.join(missing_ovf)})"
        )

    return (
        parsed,
        worst_sqnr,
        worst_set,
        input_complete,
        missing_any,
        coverage_label,
        overflow_total_text,
    )


def _evaluate_threshold(
    worst_sqnr: SqnrValue,
    output_width: int | None,
    thresholds: dict[int, float],
    *,
    sqnr_complete: bool,
) -> tuple[float | None, bool | None]:
    if output_width is None or output_width not in thresholds:
        return None, None
    thresh = thresholds[output_width]
    num = worst_sqnr.numeric_for_min()
    if num is None:
        return thresh, None
    if num < thresh:
        return thresh, False
    return thresh, True if sqnr_complete else None


def _load_json_optional(
    root: Path, rel_path: str, role: str, missing_sources: list[MissingSource]
) -> dict[str, Any] | None:
    path = root / rel_path
    if not path.is_file():
        missing_sources.append(MissingSource(rel_path, role))
        return None
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def _iter_checked_records(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    rel: str,
    data: dict[str, Any],
    observe: Callable[[dict[str, Any], ConfigKey], ConfigKey],
    rejections: list[RejectedRecord],
) -> Iterator[tuple[dict[str, Any], str, str, ParamAuth, ConfigKey]]:
    """Yield the flat records whose parameter file and configuration check out.

    Each item is (record, locator, date, authentication, configuration).
    ``observe`` builds the configuration a record claims, given the
    authenticated one. Records that fail either check go to ``rejections``.
    """
    for idx, rec in enumerate(data.get("records", [])):
        date_utc = rec.get("date_utc", "unknown")
        locator = f"records[{idx}] ({date_utc})"
        source_id = f"{rel}#{locator}"
        param_file = rec.get("parameter_file", "")
        param_sha = rec.get("parameter_file_sha256", "")
        auth = authenticate_param_file(
            root, param_file, param_sha, hash_map, auth_cache
        )
        if auth.params is None:
            rejections.append(
                RejectedRecord(
                    source_id,
                    f"parameter file `{param_file}`",
                    f"sha256 `{_short_sha(param_sha)}`",
                    auth.note,
                )
            )
            continue
        expected_cfg = _config_from_params(auth.params)
        observed_cfg = observe(rec, expected_cfg)
        err = check_config_match(observed_cfg, expected_cfg, source_id)
        if err is not None:
            rejections.append(
                RejectedRecord(
                    source_id, expected_cfg.summary(), observed_cfg.summary(), err
                )
            )
            continue
        yield rec, locator, date_utc, auth, expected_cfg


def _recorded_stage_widths(rec: dict[str, Any]) -> tuple[int, ...] | None:
    raw = rec.get("stage_widths")
    return tuple(int(w) for w in raw) if isinstance(raw, list) else None


def _make_model_entry(
    *,
    config: ConfigKey,
    schedule_label: str,
    source_path: str,
    locator: str,
    date_utc: str,
    design_revision: str,
    recorded_param_file: str,
    recorded_param_sha256: str,
    param_auth_status: str,
    raw_sets: dict[str, Any] | None,
    decimals: int,
    frames_per_set: int | None,
    thresholds: dict[int, float],
    notes: str,
) -> ModelEntry:
    (
        sets,
        worst_sqnr,
        worst_set,
        input_complete,
        missing_sets,
        coverage_label,
        ovf_total,
    ) = _score_sets(raw_sets, decimals=decimals, frames_per_set=frames_per_set)
    thresh, meets = _evaluate_threshold(
        worst_sqnr,
        config.output_width,
        thresholds,
        sqnr_complete=all(score.sqnr.kind != "missing" for score in sets.values()),
    )
    return ModelEntry(
        config=config,
        schedule_label=schedule_label,
        source_path=source_path,
        locator=locator,
        date_utc=date_utc,
        design_revision=design_revision,
        recorded_param_file=recorded_param_file,
        recorded_param_sha256=recorded_param_sha256,
        param_auth_status=param_auth_status,
        frames_per_set=frames_per_set,
        sets=sets,
        worst_sqnr=worst_sqnr,
        worst_set=worst_set,
        input_complete=input_complete,
        missing_sets=missing_sets,
        input_coverage_label=coverage_label,
        overflow_total_text=ovf_total,
        proposed_threshold_db=thresh,
        meets_proposed_threshold=meets,
        notes=notes,
    )


def _ingest_model_sizes(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    thresholds: dict[int, float],
    model_entries: list[ModelEntry],
    missing_sources: list[MissingSource],
    rejections: list[RejectedRecord],
) -> None:
    rel = "measurements/model-sizes.json"
    data = _load_json_optional(
        root,
        rel,
        "64-point and 1024-point 16-bit placeholder model SQNR/overflow runs",
        missing_sources,
    )
    if data is None:
        return

    def observe(rec: dict[str, Any], expected: ConfigKey) -> ConfigKey:
        return ConfigKey(
            size=_parse_int(rec.get("size")),
            # Records older than the width fields carry neither.
            input_width=_parse_int(rec.get("input_width", expected.input_width)),
            output_width=_parse_int(rec.get("output_width", expected.output_width)),
            stage_widths=_recorded_stage_widths(rec),
            twiddle_width=_parse_int(rec.get("twiddle_width")),
        )

    for rec, locator, date_utc, auth, expected_cfg in _iter_checked_records(
        root, hash_map, auth_cache, rel, data, observe, rejections
    ):
        label = "placeholder (1 bit/stage)"
        note = "placeholder 1 bit/stage schedule (not selected by 0006)"
        if expected_cfg.output_width != 16:
            label = "evidence config (1 bit/stage)"
            note = "evidence configuration, not a selected design"
        if expected_cfg.size == 1024 and expected_cfg.output_width == 16:
            note += "; stretch size paired with 16-bit target width"
        model_entries.append(
            _make_model_entry(
                config=expected_cfg,
                schedule_label=label,
                source_path=rel,
                locator=locator,
                date_utc=date_utc,
                design_revision="unknown",
                recorded_param_file=auth.path,
                recorded_param_sha256=auth.recorded_sha256,
                param_auth_status=auth.status,
                raw_sets=rec.get("sets"),
                decimals=4,
                frames_per_set=_parse_int(rec.get("frames_per_set")),
                thresholds=thresholds,
                notes=note,
            )
        )


def _ingest_schedule_sweep(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    thresholds: dict[int, float],
    model_entries: list[ModelEntry],
    missing_sources: list[MissingSource],
    rejections: list[RejectedRecord],
) -> None:
    rel = SCHEDULE_SWEEP_SOURCE
    data = _load_json_optional(
        root,
        rel,
        "256-point 16-bit 9-candidate growth-schedule model sweep",
        missing_sources,
    )
    if data is None:
        return
    for idx, rec in enumerate(data.get("records", [])):
        date_utc = rec.get("date_utc", "unknown")
        param_file = rec.get("parameter_file", "")
        param_sha = rec.get("parameter_file_sha256", "")
        auth = authenticate_param_file(
            root, param_file, param_sha, hash_map, auth_cache
        )
        if auth.params is None:
            rejections.append(
                RejectedRecord(
                    f"{rel}#records[{idx}] ({date_utc})",
                    f"base parameter file `{param_file}`",
                    f"sha256 `{_short_sha(param_sha)}`",
                    auth.note,
                )
            )
            continue
        base_cfg = _config_from_params(auth.params)
        expected_stages = _expected_stages_for_size(base_cfg.size or 0)
        frames = _parse_int(rec.get("frames_per_set"))
        candidates = rec.get("candidates", [])
        name_counts = Counter(str(cand.get("name")) for cand in candidates)
        for cidx, cand in enumerate(candidates):
            cand_name = str(cand.get("name", f"candidate-{cidx}"))
            locator = f"records[{idx}].candidates[{cidx}] ({date_utc})"
            source_id = f"{rel}#{locator}"
            if name_counts[cand_name] > 1:
                rejections.append(
                    RejectedRecord(
                        source_id,
                        "unique candidate name within this sweep",
                        cand_name,
                        f"{source_id}: duplicate sweep row {cand_name!r}",
                    )
                )
                continue
            sw_raw = cand.get("stage_widths")
            tw_raw = _parse_int(cand.get("twiddle_width"))
            if not isinstance(sw_raw, list) or not all(
                isinstance(w, int) and not isinstance(w, bool) for w in sw_raw
            ):
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"size={base_cfg.size} ({expected_stages} stage_widths)",
                        f"stage_widths={sw_raw!r}",
                        f"{source_id}: malformed stage_widths {sw_raw!r}",
                    )
                )
                continue
            sw = tuple(sw_raw)
            if expected_stages is None or len(sw) != expected_stages:
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"size={base_cfg.size} ({expected_stages} stage_widths)",
                        f"stage_widths={list(sw)} (len={len(sw)})",
                        f"{source_id}: stage_widths length {len(sw)} does not match "
                        f"base transform size {base_cfg.size} (expected {expected_stages})",
                    )
                )
                continue
            wsum = _parse_int(cand.get("width_sum"))
            if wsum is not None and wsum != sum(sw):
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"width_sum={sum(sw)} for stage_widths={list(sw)}",
                        f"width_sum={wsum}",
                        f"{source_id}: recorded width_sum {wsum} != sum(stage_widths) {sum(sw)}",
                    )
                )
                continue
            cfg = ConfigKey(
                base_cfg.size, base_cfg.input_width, base_cfg.output_width, sw, tw_raw
            )
            intended = SWEEP_CONFIGS_BY_NAME.get(cand_name)
            if intended is None:
                rejections.append(
                    RejectedRecord(
                        source_id,
                        "named candidate from sim/schedule_candidates.py",
                        cand_name,
                        f"{source_id}: unrecognized sweep row {cand_name!r}",
                    )
                )
                continue
            err = check_config_match(cfg, intended, f"{source_id} ({cand_name})")
            if err is not None:
                rejections.append(
                    RejectedRecord(source_id, intended.summary(), cfg.summary(), err)
                )
                continue
            note = (
                "base param sha256 only; candidate overrides stage_widths/twiddle_width"
            )
            model_entries.append(
                _make_model_entry(
                    config=cfg,
                    schedule_label=cand_name,
                    source_path=rel,
                    locator=locator,
                    date_utc=date_utc,
                    design_revision="unknown",
                    recorded_param_file=param_file,
                    recorded_param_sha256=param_sha,
                    param_auth_status=auth.status,
                    raw_sets=cand.get("sets"),
                    decimals=4,
                    frames_per_set=frames,
                    thresholds=thresholds,
                    notes=note,
                )
            )


def _ingest_fft256_smoke(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    thresholds: dict[int, float],
    model_entries: list[ModelEntry],
    rtl_entries: list[RtlEntry],
    synth_entries: list[SynthEntry],
    missing_sources: list[MissingSource],
    rejections: list[RejectedRecord],
) -> None:
    rel = "measurements/fft256-smoke.json"
    data = _load_json_optional(
        root,
        rel,
        "256-point smoke model SQNR (2-decimal) and 400-frame RTL bit-exact records",
        missing_sources,
    )
    if data is None:
        return
    for idx, rec in enumerate(data.get("records", [])):
        date_utc = rec.get("date_utc", "unknown")
        source_id = f"{rel}#records[{idx}] ({date_utc})"
        gen = rec.get("generator") or {}
        param_file = gen.get("parameter_file", "")
        param_sha = gen.get("parameter_file_sha256", "")
        auth = authenticate_param_file(
            root, param_file, param_sha, hash_map, auth_cache
        )
        if auth.params is None:
            rejections.append(
                RejectedRecord(
                    source_id,
                    f"parameter file `{param_file}` (size=256 smoke slot)",
                    f"sha256 `{_short_sha(param_sha)}`",
                    auth.note,
                )
            )
            continue
        expected_cfg = _config_from_params(auth.params)
        slot_intended = ConfigKey(
            256,
            expected_cfg.input_width,
            expected_cfg.output_width,
            expected_cfg.stage_widths if expected_cfg.size == 256 else None,
            expected_cfg.twiddle_width,
        )
        slot_err = check_config_match(expected_cfg, slot_intended, source_id)
        if slot_err is not None:
            rejections.append(
                RejectedRecord(
                    source_id,
                    "size=256 (fft256-smoke.json slot)",
                    expected_cfg.summary(),
                    slot_err,
                )
            )
            continue

        model_blk = rec.get("model") or {}
        vector_block = rec.get("vectors") or {}
        vec_sets = {
            name: details
            for name, details in (vector_block.get("sets") or {}).items()
            if isinstance(details, dict)
        }
        sizes_in_vecs = {
            _parse_int(details.get("samples_per_frame"))
            for details in vec_sets.values()
        }
        frames_by_set = {
            name: _parse_int(details.get("frames"))
            for name, details in vec_sets.items()
        }
        frames_in_vecs = set(frames_by_set.values())
        obs_size = next(iter(sizes_in_vecs)) if len(sizes_in_vecs) == 1 else None
        obs_sw = model_blk.get("stage_widths")
        observed_cfg = ConfigKey(
            size=obs_size,
            input_width=_parse_int(model_blk.get("input_width")),
            output_width=_parse_int(model_blk.get("output_width")),
            stage_widths=tuple(int(w) for w in obs_sw)
            if isinstance(obs_sw, list)
            else None,
            twiddle_width=_parse_int(model_blk.get("twiddle_width")),
        )
        err = check_config_match(observed_cfg, expected_cfg, source_id)
        if err is not None:
            rejections.append(
                RejectedRecord(
                    source_id, expected_cfg.summary(), observed_cfg.summary(), err
                )
            )
            continue

        rev = _format_revision(gen)
        frames = next(iter(frames_in_vecs)) if len(frames_in_vecs) == 1 else None
        mixed_note = "2-decimal rounded smoke record"
        if rec.get("liberty_corner"):
            mixed_note += (
                f"; mixed record's `{rec['liberty_corner']}` applies to legacy "
                "synthesis only, not model SQNR"
            )
        model_entries.append(
            _make_model_entry(
                config=expected_cfg,
                schedule_label="placeholder / selected (0006, 1 bit/stage)",
                source_path=rel,
                locator=f"records[{idx}].sqnr_simulated ({date_utc})",
                date_utc=date_utc,
                design_revision=rev,
                recorded_param_file=param_file,
                recorded_param_sha256=param_sha,
                param_auth_status=auth.status,
                raw_sets=(rec.get("sqnr_simulated") or {}).get("sets"),
                decimals=2,
                frames_per_set=frames,
                thresholds=thresholds,
                notes=mixed_note,
            )
        )

        rtl_blk = rec.get("rtl_vs_model")
        if isinstance(rtl_blk, dict):
            missing_sets = [name for name in SPEC_VECTOR_SETS if name not in vec_sets]
            total_sets = len(SPEC_VECTOR_SETS)
            set_details = ", ".join(
                f"`{name}` ({count if count is not None else 'unknown'} frames)"
                for name, count in sorted(frames_by_set.items())
            )
            stim_note = f"{total_sets - len(missing_sets)}/{total_sets} spec sets ({set_details})"
            if missing_sets:
                stim_note += f", missing {', '.join(missing_sets)}"
            if stim_sha := vector_block.get("stimulus_sha256"):
                stim_note += f", stimulus sha256 `{_short_sha(stim_sha)}`"
            bit_exact = rtl_blk.get("bit_exact")
            if bit_exact is True:
                status_note = "PASS (simulated RTL bit-exact)"
            elif bit_exact is False:
                status_note = "FAIL (RTL mismatch)"
            else:
                status_note = "unknown (bit-exact flag missing)"
            if rec.get("liberty_corner"):
                status_note += (
                    f"; `{rec['liberty_corner']}` in record applies to synthesis only"
                )
            rtl_entries.append(
                RtlEntry(
                    config=expected_cfg,
                    schedule_label="placeholder / selected (0006, 1 bit/stage)",
                    source_path=rel,
                    locator=f"records[{idx}].rtl_vs_model ({date_utc})",
                    date_utc=date_utc,
                    design_revision=rev,
                    recorded_param_file=param_file,
                    recorded_param_sha256=param_sha,
                    param_auth_status=auth.status,
                    input_set_desc=stim_note,
                    samples=_parse_int(rtl_blk.get("samples")),
                    mismatches=_parse_int(rtl_blk.get("mismatches")),
                    bit_exact=bit_exact if isinstance(bit_exact, bool) else None,
                    first_valid_cycle=_parse_int(rtl_blk.get("first_valid_cycle")),
                    status_note=status_note,
                )
            )

        if rec.get("cell_count") is not None or rec.get("area_um2") is not None:
            synth_entries.append(
                SynthEntry(
                    label=f"legacy smoke synth ({date_utc[:10]})",
                    top=rec.get("module") or "unknown",
                    config=expected_cfg,
                    source_path=rel,
                    locator=f"records[{idx}] ({date_utc})",
                    design_revision=rev,
                    corner=str(rec.get("liberty_corner", "unknown")),
                    clock_target="unconstrained (legacy smoke)",
                    instance_count=_parse_int(rec.get("cell_count")),
                    area_um2=_parse_float(rec.get("area_um2")),
                    sequential_area_um2=None,
                    macro_count=None,
                    leakage_power_nw=None,
                    notes="historical pre-#71 smoke synthesis of the generated core",
                )
            )


def _ingest_fft256_candidate(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    thresholds: dict[int, float],
    uncommitted_params: list[tuple[str, str, ConfigKey, str]],
    model_entries: list[ModelEntry],
    rtl_entries: list[RtlEntry],
    overflow_range_entries: list[OverflowRangeEntry],
    synth_entries: list[SynthEntry],
    missing_sources: list[MissingSource],
    rejections: list[RejectedRecord],
) -> None:
    rel = CANDIDATE_SOURCE
    data = _load_json_optional(
        root,
        rel,
        "256-point decision-0006 recommended & runner-up model/RTL/overflow/synth record",
        missing_sources,
    )
    if data is None:
        return
    for idx, rec in enumerate(data.get("records", [])):
        date_utc = rec.get("date_utc", "unknown")
        rev = _format_revision(rec.get("generator"))
        sweep_src = rec.get("sweep_source") or {}
        base_file = sweep_src.get("base_parameter_file", "")
        base_sha = sweep_src.get("base_parameter_file_sha256", "")
        sweep_rows = [
            entry
            for entry in model_entries
            if entry.source_path == SCHEDULE_SWEEP_SOURCE == sweep_src.get("path")
            and entry.date_utc == sweep_src.get("record_date_utc")
            and entry.recorded_param_file == base_file
            and entry.recorded_param_sha256 == base_sha
            and entry.config.size == 256
            and entry.config.twiddle_width is not None
        ]
        mixed_corner = (rec.get("tool_versions") or {}).get("liberty_corner")

        rec_blk = rec.get("recommended")
        if isinstance(rec_blk, dict):
            loc_prefix = f"records[{idx}].recommended"
            source_id = f"{rel}#{loc_prefix} ({date_utc})"
            param_file = rec_blk.get("parameter_file", "")
            param_sha = rec_blk.get("parameter_file_sha256", "")
            auth = authenticate_param_file(
                root, param_file, param_sha, hash_map, auth_cache
            )
            if auth.params is None:
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"parameter file `{param_file}` (recommended 256-pt)",
                        f"sha256 `{_short_sha(param_sha)}`",
                        auth.note,
                    )
                )
            else:
                expected_cfg = _config_from_params(auth.params)
                obs_sw = rec_blk.get("stage_widths")
                obs_cfg = ConfigKey(
                    size=expected_cfg.size,
                    input_width=expected_cfg.input_width,
                    output_width=expected_cfg.output_width,
                    stage_widths=tuple(obs_sw)
                    if isinstance(obs_sw, list)
                    and all(_parse_int(width) is not None for width in obs_sw)
                    else None,
                    twiddle_width=_parse_int(rec_blk.get("twiddle_width")),
                )
                intended_cfg = (
                    SELECTED_256_CONFIG if obs_cfg == expected_cfg else expected_cfg
                )
                err = check_config_match(obs_cfg, intended_cfg, source_id)
                if err is not None:
                    rejections.append(
                        RejectedRecord(
                            source_id, intended_cfg.summary(), obs_cfg.summary(), err
                        )
                    )
                else:
                    _append_candidate_branch(
                        rel=rel,
                        loc_prefix=loc_prefix,
                        date_utc=date_utc,
                        rev=rev,
                        cfg=expected_cfg,
                        schedule_label=f"{rec_blk.get('row', 'recommended')} (selected by 0006)",
                        param_file=param_file,
                        param_sha=param_sha,
                        param_auth_status=auth.status,
                        branch=rec_blk,
                        mixed_corner=mixed_corner,
                        thresholds=thresholds,
                        model_entries=model_entries,
                        rtl_entries=rtl_entries,
                        overflow_range_entries=overflow_range_entries,
                        synth_entries=synth_entries,
                        is_runner_up=False,
                    )

        ru_blk = rec.get("runner_up")
        if isinstance(ru_blk, dict):
            loc_prefix = f"records[{idx}].runner_up"
            source_id = f"{rel}#{loc_prefix} ({date_utc})"
            _append_candidate_rtl_controls(
                rtl_block=ru_blk.get("rtl_vs_model"),
                sweep_rows=sweep_rows,
                rel=rel,
                loc_prefix=loc_prefix,
                date_utc=date_utc,
                rev=rev,
                rtl_entries=rtl_entries,
                rejections=rejections,
            )
            ru_row = ru_blk.get("row")
            matches = [entry for entry in sweep_rows if entry.schedule_label == ru_row]
            if len(matches) != 1:
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"one authenticated sweep row in {SCHEDULE_SWEEP_SOURCE}",
                        f"row {ru_row!r} from {sweep_src.get('record_date_utc')!r}",
                        f"{source_id}: cited sweep row and base parameters could not be verified",
                    )
                )
                continue
            sweep_row = matches[0]
            ru_cfg = sweep_row.config
            ru_sha = ru_blk.get("parameter_file_sha256", "")
            obs_sw = ru_blk.get("stage_widths")
            ru_tw = _parse_int(ru_blk.get("twiddle_width"))
            wsum = _parse_int(ru_blk.get("width_sum"))
            observed_cfg = ConfigKey(
                ru_cfg.size,
                ru_cfg.input_width,
                ru_cfg.output_width,
                tuple(obs_sw)
                if isinstance(obs_sw, list) and all(type(w) is int for w in obs_sw)
                else None,
                ru_tw,
            )
            err = check_config_match(observed_cfg, ru_cfg, source_id)
            if err is not None:
                rejections.append(
                    RejectedRecord(
                        source_id, ru_cfg.summary(), observed_cfg.summary(), err
                    )
                )
                continue
            # The recorded file definition binds the runner-up to its original sweep row.
            definition = _RUNNER_UP_PARAMS_RE.match(
                str(ru_blk.get("parameter_file_definition") or "")
            )
            if (
                definition is None
                or definition["base"] != base_file
                or definition["widths"] != ru_cfg.format_schedule()
                or int(definition["twiddle"]) != ru_cfg.twiddle_width
            ):
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"recorded parameter file definition based on {base_file}",
                        ru_cfg.summary(),
                        f"{source_id}: sweep row disagrees with the runner-up parameter file definition",
                    )
                )
                continue
            expected_sum = sum(ru_cfg.stage_widths or ())
            if wsum is not None and wsum != expected_sum:
                rejections.append(
                    RejectedRecord(
                        source_id,
                        f"width_sum={expected_sum}",
                        f"width_sum={wsum}",
                        f"{source_id}: runner_up width_sum {wsum} != sum(stage_widths) {expected_sum}",
                    )
                )
                continue
            uncommitted_params.append(
                (
                    f"{rel}#{loc_prefix}",
                    ru_sha,
                    ru_cfg,
                    (
                        f"configuration matches `{sweep_row.source_path}`#{sweep_row.locator}; "
                        f"base `{base_file}` authenticated via {sweep_row.param_auth_status}"
                    ),
                )
            )
            _append_candidate_branch(
                rel=rel,
                loc_prefix=loc_prefix,
                date_utc=date_utc,
                rev=rev,
                cfg=ru_cfg,
                schedule_label=f"{ru_row} (0006 runner-up)",
                param_file=f"(uncommitted; derived from {base_file})",
                param_sha=ru_sha,
                param_auth_status="uncommitted_base_authenticated",
                branch=ru_blk,
                mixed_corner=mixed_corner,
                thresholds=thresholds,
                model_entries=model_entries,
                rtl_entries=rtl_entries,
                overflow_range_entries=overflow_range_entries,
                synth_entries=synth_entries,
                is_runner_up=True,
            )


def _append_candidate_rtl_controls(
    *,
    rtl_block: dict[str, Any] | None,
    sweep_rows: list[ModelEntry],
    rel: str,
    loc_prefix: str,
    date_utc: str,
    rev: str,
    rtl_entries: list[RtlEntry],
    rejections: list[RejectedRecord],
) -> None:
    if not isinstance(rtl_block, dict):
        return
    for idx, control in enumerate(rtl_block.get("controls") or []):
        match = (
            _RTL_FAILURE_CONTROL_RE.match(control) if isinstance(control, str) else None
        )
        if match is None:
            continue
        row_name = match["row"]
        widths = tuple(int(width) for width in match["widths"].split(","))
        locator = f"{loc_prefix}.rtl_vs_model.controls[{idx}] ({date_utc})"
        matches = [
            entry.config
            for entry in sweep_rows
            if entry.schedule_label == row_name and entry.config.stage_widths == widths
        ]
        if len(matches) != 1:
            rejections.append(
                RejectedRecord(
                    f"{rel}#{locator}",
                    f"one authenticated sweep row in {SCHEDULE_SWEEP_SOURCE}",
                    f"row {row_name!r}, stage_widths={list(widths)}",
                    "historical RTL control could not be matched to its cited sweep configuration",
                )
            )
            continue
        rtl_entries.append(
            RtlEntry(
                config=matches[0],
                schedule_label=f"{row_name} (historical control)",
                source_path=rel,
                locator=locator,
                date_utc=date_utc,
                design_revision=rev,
                recorded_param_file="",
                recorded_param_sha256="",
                param_auth_status="not_recorded",
                input_set_desc="missing (historical control)",
                samples=None,
                mismatches=None,
                bit_exact=False,
                first_valid_cycle=None,
                status_note=f"FAIL (nominal 2^{match['exponent']} scaling; see decision 0006)",
            )
        )


def _append_candidate_branch(
    *,
    rel: str,
    loc_prefix: str,
    date_utc: str,
    rev: str,
    cfg: ConfigKey,
    schedule_label: str,
    param_file: str,
    param_sha: str,
    param_auth_status: str,
    branch: dict[str, Any],
    mixed_corner: str | None,
    thresholds: dict[int, float],
    model_entries: list[ModelEntry],
    rtl_entries: list[RtlEntry],
    overflow_range_entries: list[OverflowRangeEntry],
    synth_entries: list[SynthEntry],
    is_runner_up: bool,
) -> None:
    model_blk = branch.get("model")
    if isinstance(model_blk, dict):
        note = "4-decimal decision 0006 record"
        if mixed_corner:
            note += f"; `{mixed_corner}` in record applies to synthesis only"
        model_entries.append(
            _make_model_entry(
                config=cfg,
                schedule_label=schedule_label,
                source_path=rel,
                locator=f"{loc_prefix}.model ({date_utc})",
                date_utc=date_utc,
                design_revision=rev,
                recorded_param_file=param_file,
                recorded_param_sha256=param_sha,
                param_auth_status=param_auth_status,
                raw_sets=model_blk.get("sets"),
                decimals=4,
                frames_per_set=_parse_int(model_blk.get("frames_per_set")),
                thresholds=thresholds,
                notes=note,
            )
        )

    rtl_blk = branch.get("rtl_vs_model")
    if isinstance(rtl_blk, dict):
        bit_exact = rtl_blk.get("bit_exact")
        if bit_exact is True:
            status_note = "PASS (simulated RTL, 2-frame exact check)"
        elif bit_exact is False:
            if is_runner_up:
                widths = cfg.stage_widths or ()
                equal_transitions = sum(a == b for a, b in pairwise(widths))
                rc = (
                    "generator defect #162, missing mid-pipeline width reduction; "
                    f"nominal 2^{equal_transitions} scaling with rounding or wrap residuals "
                    "in individual samples (see `spec/decisions/0006-growth-schedule.md`)"
                )
            else:
                rc = rtl_blk.get("root_cause", "RTL mismatch")
            first_mm = (rtl_blk.get("first_mismatch") or "").partition(" - ")[0]
            status_note = f"FAIL (historical at tested rev: {rc})"
            if first_mm:
                status_note += f"; first mismatch: {first_mm}"
        else:
            status_note = "unknown (bit-exact flag missing)"
        if mixed_corner:
            status_note += f"; `{mixed_corner}` in record applies to synthesis only"
        rtl_entries.append(
            RtlEntry(
                config=cfg,
                schedule_label=schedule_label,
                source_path=rel,
                locator=f"{loc_prefix}.rtl_vs_model ({date_utc})",
                date_utc=date_utc,
                design_revision=rev,
                recorded_param_file=param_file,
                recorded_param_sha256=param_sha,
                param_auth_status=param_auth_status,
                input_set_desc="`verification/test_gen_exact.py` (256, natural, pipeline=1; 2 frames = 512 samples)",
                samples=_parse_int(rtl_blk.get("expected_samples")),
                mismatches=_parse_int(rtl_blk.get("mismatches")),
                bit_exact=bit_exact if isinstance(bit_exact, bool) else None,
                first_valid_cycle=None,
                status_note=status_note,
            )
        )

    ovf_blk = branch.get("overflow_range")
    if isinstance(ovf_blk, dict):
        rnd = ovf_blk.get("random") or {}
        tone = ovf_blk.get("tone") or {}
        overflow_range_entries.append(
            OverflowRangeEntry(
                config=cfg,
                schedule_label=schedule_label,
                source_path=rel,
                locator=f"{loc_prefix}.overflow_range ({date_utc})",
                date_utc=date_utc,
                design_revision=rev,
                recorded_param_file=param_file,
                recorded_param_sha256=param_sha,
                param_auth_status=param_auth_status,
                sweep_desc="0.50..1.00 step 0.01, 100 frames/step (sim.overflow_range)",
                random_max_no_overflow=_parse_float(
                    rnd.get("max_no_overflow_fraction")
                ),
                random_first_overflow=_parse_float(rnd.get("first_overflow_fraction")),
                random_first_stage=rnd.get("first_overflow_stage"),
                random_bound=rnd.get("bound"),
                random_seeds_desc="seeds 1..20 (per overflow-range sweep rule)",
                tone_max_no_overflow=_parse_float(tone.get("max_no_overflow_fraction")),
                tone_first_overflow=_parse_float(tone.get("first_overflow_fraction")),
                tone_first_stage=tone.get("first_overflow_stage"),
                tone_bound=tone.get("bound"),
                tone_stimulus_desc="seed 1, bin N/8+0.3 (per overflow-range sweep rule)",
                notes=str(ovf_blk.get("record") or ovf_blk.get("method") or ""),
            )
        )

    syn_blk = branch.get("synthesis")
    if isinstance(syn_blk, dict):
        target = syn_blk.get("fresh_run") if not is_runner_up else syn_blk
        if isinstance(target, dict) and target.get("instance_count") is not None:
            top_match = re.search(r"\btop ([\w$]+),", target.get("request") or "")
            synth_entries.append(
                SynthEntry(
                    label=f"candidate {loc_prefix.split('.')[-1]} synth",
                    top=top_match[1] if top_match else "unknown",
                    config=cfg,
                    source_path=rel,
                    locator=f"{loc_prefix}.synthesis ({date_utc})",
                    design_revision=rev,
                    corner=str(mixed_corner or "unknown"),
                    clock_target="unconstrained",
                    instance_count=_parse_int(target.get("instance_count")),
                    area_um2=_parse_float(target.get("area_um2")),
                    sequential_area_um2=_parse_float(target.get("sequential_area_um2")),
                    macro_count=None,
                    leakage_power_nw=None,
                    notes=(
                        "pre-#162 lower bound excluding mid-pipeline rounders"
                        if is_runner_up
                        else "matches synth/fft256.synth.report.json baseline"
                    ),
                )
            )


def _ingest_overflow_range(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    overflow_range_entries: list[OverflowRangeEntry],
    missing_sources: list[MissingSource],
    rejections: list[RejectedRecord],
) -> None:
    rel = "measurements/overflow-range.json"
    data = _load_json_optional(
        root,
        rel,
        "256-point model amplitude-sweep no-overflow range records",
        missing_sources,
    )
    if data is None:
        return

    def observe(rec: dict[str, Any], expected: ConfigKey) -> ConfigKey:
        # A sweep records only its stage widths; the rest is the parameter file's.
        return replace(expected, stage_widths=_recorded_stage_widths(rec))

    for rec, locator, date_utc, auth, expected_cfg in _iter_checked_records(
        root, hash_map, auth_cache, rel, data, observe, rejections
    ):
        swp = rec.get("sweep") or {}
        sweep_desc = (
            f"{swp.get('fraction_lo', '?')}..{swp.get('fraction_hi', '?')} "
            f"step {swp.get('step', '?')}, {swp.get('frames_per_step', '?')} frames/step"
        )
        kinds = rec.get("kinds") or {}
        rnd, tone = kinds.get("random") or {}, kinds.get("tone") or {}
        rnd_seeds = rnd.get("seeds")
        rnd_seeds_desc = (
            f"seeds {min(rnd_seeds)}..{max(rnd_seeds)} ({len(rnd_seeds)} seeds)"
            if isinstance(rnd_seeds, list) and rnd_seeds
            else "unknown"
        )
        tone_seeds, tone_off = tone.get("seeds"), tone.get("bin_offset")
        tone_desc = (
            f"seeds {tone_seeds}, bin N/8+{tone_off}"
            if tone_seeds is not None and tone_off is not None
            else "unknown"
        )
        overflow_range_entries.append(
            OverflowRangeEntry(
                config=expected_cfg,
                schedule_label="placeholder / selected (0006, 1 bit/stage)",
                source_path=rel,
                locator=locator,
                date_utc=date_utc,
                design_revision="unknown",
                recorded_param_file=auth.path,
                recorded_param_sha256=auth.recorded_sha256,
                param_auth_status=auth.status,
                sweep_desc=sweep_desc,
                random_max_no_overflow=_parse_float(
                    rnd.get("max_no_overflow_fraction")
                ),
                random_first_overflow=_parse_float(rnd.get("first_overflow_fraction")),
                random_first_stage=rnd.get("first_overflow_stage"),
                random_bound=rnd.get("bound"),
                random_seeds_desc=rnd_seeds_desc,
                tone_max_no_overflow=_parse_float(tone.get("max_no_overflow_fraction")),
                tone_first_overflow=_parse_float(tone.get("first_overflow_fraction")),
                tone_first_stage=tone.get("first_overflow_stage"),
                tone_bound=tone.get("bound"),
                tone_stimulus_desc=tone_desc,
                notes="tail estimate over recorded seeds; structural worst-case bound is 0.707 FS",
            )
        )


def _ingest_synth_reports(
    root: Path,
    synth_entries: list[SynthEntry],
    missing_sources: list[MissingSource],
) -> None:
    baseline_source_hash = None
    for label, rel in (
        ("baseline unconstrained synth", "synth/fft256.synth.report.json"),
        ("clk20ns target synth", "synth/fft256.clk20ns.synth.report.json"),
    ):
        data = _load_json_optional(
            root,
            rel,
            f"pre-route synthesis area/leakage context ({label})",
            missing_sources,
        )
        if data is None:
            continue
        prov = data.get("provenance") or {}
        deck_name = (prov.get("deck") or {}).get("name", "")
        corner = (
            deck_name.split("__", 1)[1]
            if "__" in deck_name
            else (deck_name or "unknown")
        )
        clk = data.get("clock_targets") or {}
        target_ps = clk.get("delay_target_ps")
        clock_target = (
            f"{target_ps} ps ({clk.get('delay_target_basis', '')})"
            if target_ps is not None
            else "none (clock_period_ns null)"
        )
        net_sha = _short_sha(data.get("netlist_sha256"))
        source_hash = (prov.get("input") or {}).get("content_hash")
        src_sha = _short_sha(source_hash)
        top = data.get("hdl_toplevel") or "unknown"
        # Decision 0006 identifies the unconstrained wrapper baseline. The
        # clock-targeted report uses the same HDL source.
        if rel == "synth/fft256.synth.report.json" and top == "fft256_stream":
            baseline_source_hash = source_hash
        config = (
            SELECTED_256_CONFIG
            if top == "fft256_stream"
            and source_hash
            and source_hash == baseline_source_hash
            else None
        )
        synth_entries.append(
            SynthEntry(
                label=label,
                top=top,
                config=config,
                source_path=rel,
                locator=f"run_id={data.get('run_id', 'unknown')}",
                design_revision=f"unknown (netlist `{net_sha}`, src `{src_sha}`)",
                corner=corner,
                clock_target=clock_target,
                instance_count=_parse_int(data.get("instance_count")),
                area_um2=_parse_float(data.get("area_um2")),
                sequential_area_um2=_parse_float(data.get("sequential_area_um2")),
                macro_count=_parse_int(data.get("macro_instance_count")),
                leakage_power_nw=_parse_float(data.get("leakage_power_nw")),
                notes=f"pre-route Yosys {data.get('engine_version', '')} single-corner estimate",
            )
        )


def _ingest_sta_reports(
    root: Path,
    sta_entries: list[StaCornerEntry],
    missing_sources: list[MissingSource],
) -> None:
    for label, rel in (
        ("baseline (16 corners)", "timing/fft256.sta.all-corners.report.json"),
        ("clk20ns (16 corners)", "timing/fft256.clk20ns.sta.report.json"),
        ("baseline (3 signoff corners)", "timing/fft256.sta.report.json"),
    ):
        data = _load_json_optional(
            root, rel, f"pre-route STA timing/power context ({label})", missing_sources
        )
        if data is None:
            continue
        prov = data.get("provenance") or {}
        net_path = (data.get("verilog_path") or {}).get("path", "unknown")
        net_hash = _short_sha((prov.get("input") or {}).get("content_hash"))
        rev = f"unknown (netlist `{net_hash}`, klt `{prov.get('klt_version', 'unknown')}`)"
        clock_mode = str(data.get("clock_mode", "unknown"))
        clocks = (data.get("clock_targets") or {}).get("clocks") or []
        clock_period = next(
            (
                _parse_float(clock.get("period_ns"))
                for clock in clocks
                if clock.get("port") == "clk"
            ),
            None,
        )
        spef = data.get("spef_path")
        spef_path = spef.get("path") if isinstance(spef, dict) else spef
        for cidx, c in enumerate(data.get("corners", [])):
            cname = str(c.get("corner", "unknown"))
            pb = c.get("power_basis") or {}
            pb_text = (
                f"activity={pb.get('activity_source', 'unknown')}, "
                f"parasitics={pb.get('parasitics', 'unknown')}"
            )
            completeness = c.get("constraint_completeness") or {}
            endpoints = completeness.get("unconstrained_endpoints") or {}
            sta_entries.append(
                StaCornerEntry(
                    report_label=label,
                    source_path=rel,
                    locator=f"corners[{cidx}] ({cname})",
                    design_revision=rev,
                    netlist_path=net_path,
                    top=data.get("hdl_toplevel") or "unknown",
                    corner=cname,
                    binding_signoff=cname in SIGNOFF_CORNERS,
                    timing_status=str(c.get("timing_status", "unknown")),
                    worst_slack_ns=_parse_float(c.get("worst_slack_ns")),
                    worst_hold_slack_ns=_parse_float(c.get("worst_hold_slack_ns")),
                    fmax_mhz=_parse_float(c.get("fmax_mhz")),
                    estimated_power_mw=_parse_float(c.get("estimated_power_mw")),
                    power_basis=pb_text,
                    setup_violations=_parse_int(c.get("setup_violation_count")),
                    hold_violations=_parse_int(c.get("hold_violation_count")),
                    clock_mode=clock_mode,
                    clock_period_ns=clock_period,
                    geometry_source=data.get("geometry_source") or "unknown",
                    spef_path=spef_path,
                    unconstrained_endpoints=_parse_int(endpoints.get("count")),
                )
            )


def _read_postroute(
    root: Path, missing_sources: list[MissingSource]
) -> PostRouteEvidence:
    def load(path: str, role: str) -> dict[str, Any]:
        return _load_json_optional(root, path, role, missing_sources) or {}

    sta = load(POSTROUTE_STA_SOURCE, "extracted post-route STA")
    pnr = load(PNR_SOURCE, "routed dimensions and router checks")
    drc = load(DRC_SOURCE, "layout deck DRC")
    lvs = load(LVS_SOURCE, "layout vs schematic and power connectivity")
    erc = load(ERC_SOURCE, "electrical rule and antenna coverage")
    smoke = load(SDF_SMOKE_SOURCE, "SDF back-annotation smoke verdict")

    # A placement or global-route response also has area and timing fields.
    # Only the completed route supplies geometry here. Slack comes from STA.
    routed = pnr if pnr.get("stage_reached") == "route" else {}
    macros = routed.get("macros")
    extraction = sta.get("extraction") or {}
    return PostRouteEvidence(
        setup_hold_ns={
            corner: (
                _parse_float(values.get("worst_setup_slack_ns")),
                _parse_float(values.get("worst_hold_slack_ns")),
            )
            for corner, values in (sta.get("corners") or {}).items()
        },
        constraints=sta.get("constraints") or {},
        extraction_engine=extraction.get("engine") or "missing",
        interconnect_corner=extraction.get("interconnect_corner") or "missing",
        route_stage=pnr.get("stage_reached") or "missing",
        die_area_um2=_parse_float(routed.get("die_area_um2")),
        core_area_um2=_parse_float(routed.get("core_area_um2")),
        utilization_pct=_parse_float(routed.get("utilization_pct")),
        route_drc_count=_parse_int(routed.get("route_drc_violation_count")),
        antenna_count=_parse_int(routed.get("antenna_violation_count")),
        macro_count=len(macros) if isinstance(macros, list) else None,
        drc_status=drc.get("status") or "missing",
        drc_count=_parse_int(drc.get("violation_count")),
        lvs_status=lvs.get("status") or "missing",
        power_connectivity=(lvs.get("power_connectivity") or {}).get("status")
        or "missing",
        body_verification=(lvs.get("body_verification") or {}).get("status")
        or "missing",
        erc_status=erc.get("erc_status") or "missing",
        antenna_status=erc.get("status") or "missing",
        smoke_corner=smoke.get("corner") or "missing",
        smoke_verdict=smoke.get("klt_verdict") or "missing",
    )


def _ingest_rtl_exact(
    root: Path,
    hash_map: dict[tuple[str, str], str],
    auth_cache: dict[tuple[str, str], ParamAuth],
    rtl_entries: list[RtlEntry],
    missing_sources: list[MissingSource],
    rejections: list[RejectedRecord],
) -> None:
    rel = RTL_EXACT_SOURCE
    data = _load_json_optional(
        root,
        rel,
        "64-point 16-bit and 256-point 12/18-bit RTL bit-exact records",
        missing_sources,
    )
    if data is None:
        return

    def observe(rec: dict[str, Any], _expected: ConfigKey) -> ConfigKey:
        return ConfigKey(
            size=_parse_int(rec.get("size")),
            input_width=_parse_int(rec.get("input_width")),
            output_width=_parse_int(rec.get("output_width")),
            stage_widths=_recorded_stage_widths(rec),
            twiddle_width=_parse_int(rec.get("twiddle_width")),
        )

    for rec, locator, date_utc, auth, expected_cfg in _iter_checked_records(
        root, hash_map, auth_cache, rel, data, observe, rejections
    ):
        stimulus = rec.get("stimulus") or {}
        sets = ", ".join(
            f"`{name}` ({d.get('frames')} frames, "
            + (
                f"seeds {min(d['seeds'])}..{max(d['seeds'])})"
                if d.get("seeds")
                else f"seed {d.get('seed', 'missing')})"
            )
            for name, d in (stimulus.get("sets") or {}).items()
        )
        bit_exact = rec.get("bit_exact")
        if bit_exact is True:
            status_note = "PASS (simulated RTL bit-exact, provisional spec)"
        elif bit_exact is False:
            status_note = f"FAIL (first mismatch: {rec.get('first_mismatch')})"
        else:
            status_note = "unknown (bit-exact flag missing)"
        rtl_entries.append(
            RtlEntry(
                config=expected_cfg,
                schedule_label="evidence record (1 bit/stage)",
                source_path=rel,
                locator=locator,
                date_utc=date_utc,
                design_revision=_format_revision(rec.get("generator")),
                recorded_param_file=auth.path,
                recorded_param_sha256=auth.recorded_sha256,
                param_auth_status=auth.status,
                input_set_desc=(
                    f"{sets or 'missing'}, stimulus sha256 "
                    f"`{_short_sha(stimulus.get('sha256'))}`"
                ),
                samples=_parse_int(rec.get("samples")),
                mismatches=_parse_int(rec.get("mismatches")),
                bit_exact=bit_exact if isinstance(bit_exact, bool) else None,
                first_valid_cycle=None,
                status_note=status_note,
            )
        )


def _width_gaps(report: CharacterizationReport) -> list[str]:
    """What the 12/18-bit rows still lack at 256 points, from the records."""
    thresholds = sqnr_thresholds(report.spec_rows)
    gaps = []
    for width, role in OTHER_WIDTHS:

        def at_width(e: ModelEntry | RtlEntry, width: int = width) -> bool:
            c = e.config
            return (c.size, c.input_width, c.output_width) == (256, width, width)

        missing = []
        if not any(at_width(e) and e.input_complete for e in report.model_entries):
            missing.append("model")
        if not any(at_width(e) and e.bit_exact is True for e in report.rtl_entries):
            missing.append("bit-exact RTL")
        if missing:
            limit = thresholds.get(width)
            bar = "" if limit is None else f" (>= {limit:.0f} dB)"
            gaps.append(
                f"{width}/{width}-bit {role}{bar} has no "
                f"{' or '.join(missing)} record at 256 points"
            )
    return gaps


def build_characterization(root: Path | str = REPO_ROOT) -> CharacterizationReport:
    root_path = Path(root)
    spec_path = root_path / "spec" / "fft-rows.json"
    if not spec_path.is_file():
        raise ValueError("missing required spec projection: spec/fft-rows.json")
    spec_doc = json.loads(spec_path.read_text(encoding="utf-8"))
    spec_rows = {row["id"]: row for row in spec_doc.get("rows", [])}
    thresholds = sqnr_thresholds(spec_rows)

    missing_sources: list[MissingSource] = []
    rejections: list[RejectedRecord] = []
    auth_cache: dict[tuple[str, str], ParamAuth] = {}
    uncommitted_params: list[tuple[str, str, ConfigKey, str]] = []

    manifest_doc = _load_json_optional(
        root_path,
        "manifests/sky130-dsp-fft.json",
        "block manifest item 8 citation check",
        missing_sources,
    )
    manifest_evidence = (manifest_doc or {}).get("evidence") or {}
    item8_cited = any(key == "8" or key.startswith("8.") for key in manifest_evidence)
    if not (root_path / "manifests" / "design-evidence-tiers.md").is_file():
        missing_sources.append(
            MissingSource(
                "manifests/design-evidence-tiers.md",
                "T1 item 8 requirements reference",
            )
        )

    hash_map = parse_0006_hash_mapping(root_path, missing_sources)

    model_entries: list[ModelEntry] = []
    rtl_entries: list[RtlEntry] = []
    overflow_range_entries: list[OverflowRangeEntry] = []
    synth_entries: list[SynthEntry] = []
    sta_entries: list[StaCornerEntry] = []

    _ingest_model_sizes(
        root_path,
        hash_map,
        auth_cache,
        thresholds,
        model_entries,
        missing_sources,
        rejections,
    )
    _ingest_schedule_sweep(
        root_path,
        hash_map,
        auth_cache,
        thresholds,
        model_entries,
        missing_sources,
        rejections,
    )
    _ingest_fft256_smoke(
        root_path,
        hash_map,
        auth_cache,
        thresholds,
        model_entries,
        rtl_entries,
        synth_entries,
        missing_sources,
        rejections,
    )
    _ingest_fft256_candidate(
        root_path,
        hash_map,
        auth_cache,
        thresholds,
        uncommitted_params,
        model_entries,
        rtl_entries,
        overflow_range_entries,
        synth_entries,
        missing_sources,
        rejections,
    )
    _ingest_rtl_exact(
        root_path,
        hash_map,
        auth_cache,
        rtl_entries,
        missing_sources,
        rejections,
    )
    _ingest_overflow_range(
        root_path,
        hash_map,
        auth_cache,
        overflow_range_entries,
        missing_sources,
        rejections,
    )
    _ingest_synth_reports(root_path, synth_entries, missing_sources)
    _ingest_sta_reports(root_path, sta_entries, missing_sources)

    model_entries.sort(key=lambda e: (e.config.sort_key(), e.source_path, e.locator))
    rtl_entries.sort(key=lambda e: (e.config.sort_key(), e.source_path, e.locator))
    overflow_range_entries.sort(
        key=lambda e: (e.config.sort_key(), e.source_path, e.locator)
    )
    param_auths = sorted(auth_cache.values(), key=lambda a: (a.path, a.recorded_sha256))

    return CharacterizationReport(
        spec_status=str(spec_doc.get("status", "unknown")),
        spec_source_file=str((spec_doc.get("source") or {}).get("file", "unknown")),
        spec_source_hash=str(
            (spec_doc.get("source") or {}).get("content_hash", "unknown")
        ),
        spec_rows=spec_rows,
        manifest_item8_cited=item8_cited,
        param_auths=param_auths,
        uncommitted_params=uncommitted_params,
        model_entries=model_entries,
        rtl_entries=rtl_entries,
        overflow_range_entries=overflow_range_entries,
        synth_entries=synth_entries,
        sta_entries=sta_entries,
        postroute=_read_postroute(root_path, missing_sources),
        missing_sources=missing_sources,
        rejections=rejections,
    )


def _clock_summary(report: CharacterizationReport) -> str:
    target_entries = [
        e
        for e in report.sta_entries
        if e.top == "fft256_stream"
        and e.binding_signoff
        and e.clock_period_ns == TARGET_CLOCK_PERIOD_NS
        and e.timing_status == "constrained"
        and e.worst_slack_ns is not None
    ]
    if any(e.worst_slack_ns < 0 for e in target_entries):
        outcome = "50 MHz setup target missed in pre-route STA"
    elif target_entries:
        outcome = "Reported 50 MHz setup slack is nonnegative at the available pre-route binding corners"
    else:
        outcome = "50 MHz setup outcome unknown"
    slacks = [
        f"`{e.worst_slack_ns:+.3f} ns` (`{e.source_path}`#{e.locator})"
        for e in target_entries
        if e.corner == "ss_100C_1v60"
    ]
    return f"{outcome}. Binding `ss_100C_1v60` setup slack at 20 ns is {' / '.join(slacks) or 'missing'}."


def _power_coverage(report: CharacterizationReport) -> str:
    leakage_corners = sorted(
        {e.corner for e in report.synth_entries if e.leakage_power_nw is not None}
    )
    power_bases = sorted(
        {e.power_basis for e in report.sta_entries if e.estimated_power_mw is not None}
    )
    leakage = (
        "pre-route synth leakage (" + ", ".join(f"`{c}`" for c in leakage_corners) + ")"
        if leakage_corners
        else "pre-route synth leakage: missing"
    )
    sta = (
        f"pre-route STA power ({'; '.join(power_bases)})"
        if power_bases
        else "pre-route STA power: missing"
    )
    return f"{leakage}; {sta}; post-route: missing"


def _number(value: float | None) -> str:
    return "missing" if value is None else str(value).removesuffix(".0")


def _routed_area(post: PostRouteEvidence) -> str:
    return f"die {_number(post.die_area_um2)} / core {_number(post.core_area_um2)} um^2"


def _postroute_setup_summary(post: PostRouteEvidence) -> str:
    outcomes = [
        f"`{corner}` {'misses' if setup < 0 else 'meets'} setup"
        for corner, (setup, _) in post.setup_hold_ns.items()
        if setup is not None
    ]
    if not outcomes:
        return f"Extracted setup slack missing (`{POSTROUTE_STA_SOURCE}`)."
    period = _number(post.constraints.get("clock_period_ns"))
    return f"At {period} ns in extracted STA, {', '.join(outcomes)} (`{POSTROUTE_STA_SOURCE}`)."


def _row_summary(report: CharacterizationReport, row_id: str) -> tuple[str, str]:
    model_sizes = sorted({e.config.size for e in report.model_entries if e.config.size})
    rtl_pass_sizes = sorted(
        {
            e.config.size
            for e in report.rtl_entries
            if e.config.size and e.bit_exact is True
        }
    )
    rtl_fails = [e for e in report.rtl_entries if e.bit_exact is False]
    model_widths = sorted(
        {
            e.config.format_widths()
            for e in report.model_entries
            if e.config.input_width is not None and e.config.output_width is not None
        }
    )
    rtl_widths = sorted(
        {
            e.config.format_widths()
            for e in report.rtl_entries
            if e.bit_exact is True and e.config.input_width is not None
        }
    )
    synth_reports = [
        e for e in report.synth_entries if e.source_path.startswith("synth/")
    ]
    post = report.postroute
    route_scope = (
        "P&R: selected 256-pt, 16/16-bit schedule only"
        if post.route_stage == "route"
        else f"P&R stage: {post.route_stage}"
    ) + f" (`{PNR_SOURCE}`)"

    if row_id == "fft-size":
        ms = ", ".join(str(s) for s in model_sizes) or "missing"
        rs = ", ".join(str(s) for s in rtl_pass_sizes) or "missing"
        missing_model = [s for s in (64, 256, 1024) if s not in model_sizes]
        missing_rtl = [s for s in (64, 256, 1024) if s not in rtl_pass_sizes]
        gap = (
            f"missing model sizes: {missing_model or 'none'}; "
            f"missing bit-exact RTL sizes: {missing_rtl or 'none'}"
        )
        return f"model ({ms}); rtl pass ({rs}); {route_scope}", gap

    if row_id == "input-output-width":
        mw = ", ".join(f"{w}b" for w in model_widths) or "missing"
        rw = ", ".join(f"{w}b" for w in rtl_widths) or "missing"
        gap = "; ".join(
            _width_gaps(report)
            or [
                "12/18-bit model and RTL records exist at 256 points only (evidence configurations)"
            ]
        )
        return f"model ({mw}); rtl pass ({rw}); {route_scope}", gap

    if row_id == "internal-growth-and-scaling":
        n_mcfg = len({e.config for e in report.model_entries})
        n_rcfg = len({e.config for e in report.rtl_entries})
        fail_txt = (
            "; ".join(e.failure_summary() for e in rtl_fails)
            or "no failed RTL entries loaded"
        )
        return (
            f"model ({n_mcfg} configs); rtl ({n_rcfg} configs, {len(rtl_fails)} failing); {route_scope}",
            f"0006 selects 256-pt `17..24`, tw=16 only; 64/1024 schedules are placeholders; {fail_txt}",
        )

    if row_id == "sqnr-vs-double-precision":
        worst = min(
            (
                e
                for e in report.model_entries
                if e.config == SELECTED_256_CONFIG and e.worst_sqnr.kind != "missing"
            ),
            key=lambda e: (e.worst_sqnr.numeric_for_min(), -e.worst_sqnr.decimals),
            default=None,
        )
        sel_txt = "selected 256-pt model SQNR missing"
        if worst is not None:
            sel_txt = (
                f"selected 256-pt worst available model SQNR {worst.worst_sqnr.format(with_unit=True)} "
                f"(`{worst.worst_set}`) from `{worst.source_path}`#{worst.locator}"
            )
        fails = [e for e in report.model_entries if e.meets_proposed_threshold is False]
        fail_txt = (
            "; ".join(
                f"N={e.config.format_size()} {e.schedule_label}: {e.worst_sqnr.format(with_unit=True)} < {e.proposed_threshold_db:.0f} dB"
                for e in fails
            )
            or "none"
        )
        thresholds = sqnr_thresholds(report.spec_rows)
        width_txt = []
        for width, _ in OTHER_WIDTHS:
            scored = [
                e
                for e in report.model_entries
                if e.config.size == 256
                and e.config.output_width == width
                and e.input_complete
            ]
            if not scored:
                width_txt.append(f"{width}-bit unmeasured")
                continue
            low = min(scored, key=lambda e: e.worst_sqnr.numeric_for_min())
            width_txt.append(
                f"256-pt {width}-bit worst model SQNR {low.worst_sqnr.format(with_unit=True)}"
                + (f" vs >= {thresholds[width]:.0f} dB" if width in thresholds else "")
            )
        return (
            f"model ({len(report.model_entries)} records, corner=N/A); rtl: bit-exact proxy only; post-route SQNR: missing",
            f"Provisional thresholds (spec `{report.spec_status}`): {sel_txt}; below threshold: {fail_txt}; {'; '.join(width_txt)}",
        )

    if row_id == "overflow":
        if report.overflow_range_entries:
            ov0 = report.overflow_range_entries[0]
            sweep_txt = (
                f"amplitude sweep ({len(report.overflow_range_entries)} records; "
                f"example for {ov0.schedule_label}, {ov0.config.summary()}, "
                f"from `{ov0.source_path}`#{ov0.locator}: "
                f"random max {_fmt_opt_float(ov0.random_max_no_overflow, 2)} FS / "
                f"first {_fmt_opt_float(ov0.random_first_overflow, 2)} at {ov0.random_first_stage or 'none'}, "
                f"tone max {_fmt_opt_float(ov0.tone_max_no_overflow, 2)} FS)"
            )
        else:
            sweep_txt = "amplitude sweep MISSING"
        return (
            f"model fixed-sets ({len(report.model_entries)} records); {sweep_txt}; post-route overflow: missing",
            "64/1024 and non-finalist 256-pt schedules lack amplitude-sweep records",
        )

    if row_id == "clock":
        return (
            f"pre-route STA ({'present' if report.sta_entries else 'missing'}). {_postroute_setup_summary(post)}",
            f"{_clock_summary(report)} Post-route Fmax is unmeasured.",
        )

    if row_id == "area-budget":
        if synth_reports:
            syn_txt = "; ".join(
                f"{s.label}: {_fmt_opt_float(s.instance_count, 0)} cells, {_fmt_opt_float(s.area_um2, 4)} um^2 (`{s.corner}`)"
                for s in synth_reports
            )
        else:
            syn_txt = "pre-route synth reports missing"
        return (
            f"pre-route synth ({len(synth_reports)} standalone reports). Routed {_routed_area(post)} (`{PNR_SOURCE}`)",
            f"Spec area budget unset; {syn_txt}",
        )

    if row_id == "storage":
        if synth_reports:
            macros = ", ".join(
                f"{s.label}: {_fmt_opt_float(s.macro_count, 0)} SRAM macros"
                for s in synth_reports
            )
        else:
            macros = "pre-route synth reports missing"
        return (
            (
                f"pre-route synth ({'present' if synth_reports else 'missing'}). Routed macro count "
                f"{_number(post.macro_count)} (`{PNR_SOURCE}`)"
            ),
            macros,
        )

    if row_id == "signoff":
        return (
            (
                f"Deck DRC {post.drc_status} (`{DRC_SOURCE}`), LVS {post.lvs_status} (`{LVS_SOURCE}`), "
                f"ERC connectivity {post.erc_status} (`{ERC_SOURCE}`)"
            ),
            (
                f"Router antenna net violations: {_number(post.antenna_count)} (`{PNR_SOURCE}`). "
                "See §6.1 for deck coverage, body verification and antenna status."
            ),
        )

    return "missing", "unmapped row"


def _fmt_opt_float(val: float | None, digits: int, suffix: str = "") -> str:
    return "missing" if val is None else f"{val:.{digits}f}{suffix}"


def _fmt_signed_float(val: float | None, digits: int, suffix: str = "") -> str:
    return "missing" if val is None else f"{val:+.{digits}f}{suffix}"


def _clean_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _postroute_section(post: PostRouteEvidence) -> list[str]:
    timing_note = "Extracted STA corner records are missing"
    if post.setup_hold_ns:
        constraints = post.constraints
        period = _number(constraints.get("clock_period_ns"))
        propagated = str(constraints.get("propagated", "missing")).lower()
        io_delays = constraints.get("io_delays", "missing")
        io_text = "unspecified" if io_delays is None else str(io_delays)
        timing_note = (
            f"Clock period {period} ns, propagated clock `{propagated}`, I/O delays {io_text}. "
            f"The record uses {post.extraction_engine} with interconnect corner `{post.interconnect_corner}` "
            f"and covers {len(post.setup_hold_ns)} Liberty corners"
        )
    lines = [
        "### 6.1 Post-route evidence for the selected implementation",
        "",
        (
            f"These rows apply only to `fft256_stream` with {SELECTED_256_CONFIG.summary()} "
            "(`spec/decisions/0006-growth-schedule.md`, `layout/README.md`)."
        ),
        "",
        (
            f"**Extracted STA.** {timing_note} (`{POSTROUTE_STA_SOURCE}`). "
            "The spec requests all 16 shipped corners (`spec/fft-rows.json`)."
        ),
        "",
        "| Liberty corner | Worst setup slack (ns) | Worst hold slack (ns) |",
        "|---|---:|---:|",
    ]
    for corner in dict.fromkeys((*SIGNOFF_CORNERS, *post.setup_hold_ns)):
        setup, hold = post.setup_hold_ns.get(corner, (None, None))
        setup_text = "missing" if setup is None else f"{setup:+}"
        hold_text = "missing" if hold is None else f"{hold:+}"
        lines.append(f"| `{corner}` | {setup_text} | {hold_text} |")
    lines.extend(
        [
            "",
            "| Metric | Recorded result | Scope and source |",
            "|---|---|---|",
            (
                f"| Routed area | {_routed_area(post)} | Utilization (%) {_number(post.utilization_pct)} "
                f"(`{PNR_SOURCE}`). |"
            ),
            (
                f"| Router checks | {_number(post.route_drc_count)} route DRC violations, "
                f"{_number(post.antenna_count)} antenna net violations | Detailed route (`{PNR_SOURCE}`). |"
            ),
            (
                f"| Deck DRC | {post.drc_status} | Violation count `{_number(post.drc_count)}`. "
                "FEOL off, antenna and density unchecked "
                f"(`{DRC_SOURCE}`, `layout/README.md` under Deck DRC). |"
            ),
            (
                f"| LVS | {post.lvs_status} | Power connectivity `{post.power_connectivity}`, "
                f"body verification `{post.body_verification}` (`{LVS_SOURCE}`). |"
            ),
            (
                f"| ERC | Connectivity `{post.erc_status}` | Top-level status (antenna) `{post.antenna_status}` "
                f"(`{ERC_SOURCE}`). |"
            ),
            (
                f"| SDF smoke | {_clean_cell(post.smoke_verdict)} | `{post.smoke_corner}` "
                f"(`{SDF_SMOKE_SOURCE}`). A passing SDF-annotated functional comparison is missing. |"
            ),
            (
                "| Extracted Fmax (MHz) | missing | The P&R flow estimates timing at global route "
                "(`layout/README.md`). |"
            ),
            "| Post-route / activity-driven power (mW) | missing | See §§6.2–6.3 for pre-route power coverage. |",
        ]
    )
    return lines


def render_markdown(root: Path | str = REPO_ROOT) -> str:
    report = build_characterization(root)
    lines: list[str] = []

    lines.append("# FFT Characterization Evidence Table (Provisional)")
    lines.append("")
    lines.append(
        "> **Status**: Provisional working evidence table derived strictly from committed "
        f"records (`spec/fft-rows.json` status: `{report.spec_status}`, not ratified). "
        "All figures are pre-silicon results from simulation, synthesis, layout and verification tools. This table does not cite "
        "T1 item 8 in `manifests/sky130-dsp-fft.json` "
        f"(currently `{'cited' if report.manifest_item8_cited else 'uncited'}`), does not "
        "rewrite any source record, and launches no RTL, synthesis or physical run. "
        "`#159` owns new functional runs and `#5` remains the T1 tracker."
    )
    lines.append("")
    lines.append("## Clean-checkout reproduction")
    lines.append("")
    lines.append("```sh")
    lines.append(
        "python3 -m sim.characterization --write measurements/fft-characterization.md"
    )
    lines.append("python3 -m sim.characterization --check")
    lines.append(".venv/bin/python -m unittest sim.test_characterization")
    lines.append("```")
    lines.append("")

    lines.append("## 1. Spec rows (`spec/fft-rows.json`) and coverage gaps")
    lines.append("")
    lines.append(
        f"Source projection: `spec/fft-rows.json` (status: **`{report.spec_status}`**, "
        f"projected from `{report.spec_source_file}`, `{report.spec_source_hash}`). "
        "Proposed thresholds remain provisional until spec ratification."
    )
    lines.append("")
    lines.append(
        "| Row ID | Parameter | Proposed target (provisional) | Proposed fallback / stretch (provisional) | Evidence stages present | Coverage and gaps |"
    )
    lines.append("|---|---|---|---|---|---|")
    for row_id in CORE_SPEC_ROW_IDS + PHYSICAL_SPEC_ROW_IDS:
        row = report.spec_rows.get(row_id)
        if row is None:
            lines.append(
                f"| `{row_id}` | missing | missing | missing | missing | row absent from `spec/fft-rows.json` |"
            )
            continue
        fb_st = f"fallback: {row['fallback']}; stretch: {row['stretch']}"
        stages, gap = _row_summary(report, row_id)
        lines.append(
            f"| `{row_id}` | {_clean_cell(row['parameter'])} | {_clean_cell(row['target'])} | "
            f"{_clean_cell(fb_st)} | {_clean_cell(stages)} | {_clean_cell(gap)} |"
        )
    lines.append(
        "| `(no spec row — power)` | Power | none (`spec/spec.md` open item) | — | "
        f"{_clean_cell(_power_coverage(report))} | "
        "T1 item 8 (`manifests/design-evidence-tiers.md`) requires digital power across the corner set. Post-route power remains unmeasured. |"
    )
    lines.append("")

    lines.append("## 2. Parameter-file authentication and hash provenance")
    lines.append("")
    lines.append(
        "Configurations recovered from parameter files are authenticated against the recorded "
        "sha256 and the comment-only hash mapping in `spec/decisions/0006-growth-schedule.md` (#276). "
        "Original recorded hashes are preserved verbatim."
    )
    lines.append("")
    lines.append(
        "| Parameter file / record | Recorded sha256 | Current sha256 | Auth status | Authenticated configuration | Note |"
    )
    lines.append("|---|---|---|---|---|---|")
    for auth in report.param_auths:
        cfg_str = (
            _config_from_params(auth.params).summary()
            if auth.params
            else "unauthenticated"
        )
        lines.append(
            f"| `{auth.path}` | `{auth.recorded_sha256}` | "
            f"`{auth.current_sha256 or 'missing'}` | `{auth.status}` | "
            f"{_clean_cell(cfg_str)} | {_clean_cell(auth.note)} |"
        )
    for src_loc, rec_sha, cfg, note in report.uncommitted_params:
        lines.append(
            f"| `{src_loc}` (uncommitted file) | `{rec_sha}` | `uncommitted` | "
            f"`uncommitted_base_authenticated` | {_clean_cell(cfg.summary())} | {_clean_cell(note)} |"
        )
    lines.append("")

    lines.append("## 3. Model SQNR and fixed-vector overflow by configuration")
    lines.append("")
    lines.append(
        f"- **Exact comparison reference**: {MODEL_SQNR_REF}.\n"
        "- **Units**: SQNR in `dB` (`+inf (exact)` for zero error, `missing` for null/absent, distinct from `0`); "
        "overflow in `components` (`0` distinct from `missing`).\n"
        "- **Corner**: `N/A` (cornerless fixed-point model simulation; any `liberty_corner` field in a mixed "
        "smoke or candidate JSON record describes its synthesis leg only).\n"
        "- **Provisional thresholds**: "
        + ", ".join(
            f"`>= {db:.0f} dB` at {w}-bit"
            for w, db in sorted(sqnr_thresholds(report.spec_rows).items())
        )
        + " output (`sqnr-vs-double-precision`), "
        "`0` overflow components on the four fixed spec sets (`overflow`). "
        "The worst SQNR is taken over the spec sets shown below."
    )
    lines.append("")
    lines.append(
        "| Size | In/Out (b) | Stage widths | Tw (b) | Schedule | Stage | Corner | "
        "`random50` (dB / ovf) | `random70` (dB / ovf) | `tone50` (dB / ovf) | `tone90` (dB / ovf) | "
        "Worst SQNR (dB) | Worst set | Total ovf | Input coverage | vs proposed threshold | "
        "Design revision | Recorded param sha256 | Source & locator | Notes |"
    )
    lines.append("|" + "---|" * 20)
    for e in report.model_entries:
        if e.proposed_threshold_db is None:
            verdict = "no threshold"
        elif e.meets_proposed_threshold is None:
            verdict = f"missing (vs >= {e.proposed_threshold_db:.0f} dB)"
        elif e.meets_proposed_threshold:
            if e.worst_sqnr.kind == "exact_inf":
                verdict = (
                    f"PASS (+inf vs >= {e.proposed_threshold_db:.0f} dB, provisional)"
                )
            else:
                assert e.worst_sqnr.value is not None
                margin = e.worst_sqnr.value - e.proposed_threshold_db
                verdict = f"PASS ({margin:+.{e.worst_sqnr.decimals}f} dB vs >= {e.proposed_threshold_db:.0f} dB, provisional)"
        else:
            assert e.worst_sqnr.value is not None
            margin = e.worst_sqnr.value - e.proposed_threshold_db
            verdict = f"FAIL ({margin:+.{e.worst_sqnr.decimals}f} dB vs >= {e.proposed_threshold_db:.0f} dB, provisional)"
        lines.append(
            f"| {e.config.format_size()} | {e.config.format_widths()} | "
            f"`{e.config.format_schedule()}` | {e.config.format_twiddle()} | "
            f"{_clean_cell(e.schedule_label)} | `{e.evidence_stage}` | `{e.corner}` | "
            f"{e.sets['random50'].format_cell()} | {e.sets['random70'].format_cell()} | "
            f"{e.sets['tone50'].format_cell()} | {e.sets['tone90'].format_cell()} | "
            f"{e.worst_sqnr.format(with_unit=False)} | `{e.worst_set}` | "
            f"{e.overflow_total_text} | {_clean_cell(e.input_coverage_label)} | "
            f"{_clean_cell(verdict)} | {_clean_cell(e.design_revision)} | "
            f"`{_short_sha(e.recorded_param_sha256)}` | "
            f"`{e.source_path}`#{_clean_cell(e.locator)} | {_clean_cell(e.notes)} |"
        )

    present_model_configs = {e.config for e in report.model_entries}
    for cfg, label in EXPECTED_BASELINE_CONFIGS:
        if cfg not in present_model_configs:
            lines.append(
                f"| {cfg.format_size()} | {cfg.format_widths()} | `{cfg.format_schedule()}` | "
                f"{cfg.format_twiddle()} | {_clean_cell(label)} | `model` | `N/A` | "
                "missing / missing | missing / missing | missing / missing | missing / missing | "
                "missing | `none` | missing | incomplete (0/4 spec sets; missing: random50, random70, tone50, tone90) | "
                "missing | `unknown` | `missing` | none | expected source missing or rejected |"
            )

    for sz, width, sched, tw, desc in (
        (
            "64",
            "12/12",
            "unselected",
            "16",
            "fallback size + fallback width (>= 40 dB provisional)",
        ),
        (
            "256",
            "12/12",
            "unselected",
            "16",
            "target size + fallback width (>= 40 dB provisional)",
        ),
        (
            "256",
            "18/18",
            "unselected",
            "16",
            "target size + stretch width (>= 70 dB provisional)",
        ),
        (
            "1024",
            "18/18",
            "unselected",
            "16",
            "stretch size + stretch width (>= 70 dB provisional)",
        ),
    ):
        if any(
            str(e.config.size) == sz and e.config.format_widths() == width
            for e in report.model_entries
        ):
            continue
        lines.append(
            f"| {sz} | {width} | `{sched}` | {tw} | {_clean_cell(desc)} | `model` | `N/A` | "
            "missing / missing | missing / missing | missing / missing | missing / missing | "
            "missing | `none` | missing | incomplete (0/4 spec sets; missing: random50, random70, tone50, tone90) | "
            "missing | `unknown` | `missing` | none | unmeasured spec configuration |"
        )
    lines.append("")

    lines.append("## 4. RTL bit-exact comparison by configuration")
    lines.append("")
    lines.append(
        f"- **Comparison reference**: {RTL_EXACT_REF} (distinct from Model SQNR vs double precision).\n"
        "- **Units**: `mismatches/samples` (exact integer sample count); latency in `clocks` when recorded.\n"
        "- **Corner**: `N/A` (cornerless functional RTL simulation; synthesis Liberty corners in mixed records describe synthesis only)."
    )
    lines.append("")
    lines.append(
        "| Size | In/Out (b) | Stage widths | Tw (b) | Schedule | Stage | Corner | "
        "Input set | Mismatches / samples | Bit-exact | First valid (clocks) | "
        "Design revision | Recorded param sha256 | Source & locator | Status & notes |"
    )
    lines.append("|" + "---|" * 15)
    for e in report.rtl_entries:
        be = "missing" if e.bit_exact is None else ("true" if e.bit_exact else "false")
        fvc = "missing" if e.first_valid_cycle is None else str(e.first_valid_cycle)
        lines.append(
            f"| {e.config.format_size()} | {e.config.format_widths()} | "
            f"`{e.config.format_schedule()}` | {e.config.format_twiddle()} | "
            f"{_clean_cell(e.schedule_label)} | `{e.evidence_stage}` | `{e.corner}` | "
            f"{_clean_cell(e.input_set_desc)} | {e.format_counts()} | `{be}` | {fvc} | "
            f"{_clean_cell(e.design_revision)} | `{_short_sha(e.recorded_param_sha256)}` | "
            f"`{e.source_path}`#{_clean_cell(e.locator)} | {_clean_cell(e.status_note)} |"
        )
    if not any(e.config == SELECTED_256_CONFIG for e in report.rtl_entries):
        lines.append(
            f"| 256 | 16/16 | `{SELECTED_256_CONFIG.format_schedule()}` | 16 | "
            "selected (0006, 256-pt) | `rtl` | `N/A` | missing | missing/missing | `missing` | "
            "missing | `unknown` | `missing` | none | missing (source missing or rejected) |"
        )
    sweep_configs = set(SWEEP_CONFIGS_BY_NAME.values())
    missing_rtl_sweep = sweep_configs - {e.config for e in report.rtl_entries}
    if missing_rtl_sweep:
        twiddles = ", ".join(
            str(width)
            for width in sorted(
                {
                    cfg.twiddle_width
                    for cfg in missing_rtl_sweep
                    if cfg.twiddle_width is not None
                }
            )
        )
        lines.append(
            f"| 256 | 16/16 | `other {len(missing_rtl_sweep)} sweep schedules` | "
            f"{twiddles or 'unknown'} | schedule-sweep configurations | `rtl` | `N/A` | "
            "missing | missing/missing | `missing` | missing | `unknown` | `missing` | none | "
            "missing (no usable committed RTL record in `measurements/`; `#159` owns new functional runs) |"
        )
    for sz, width, sched, tw, label, note in (
        (
            "64",
            "16/16",
            "17,18,19,20,21,22",
            "16",
            "placeholder (64-pt)",
            "missing (no committed RTL record in `measurements/`)",
        ),
        (
            "1024",
            "16/16",
            "17,18,19,20,21,22,23,24,25,26",
            "16",
            "placeholder (1024-pt)",
            "missing (no committed RTL record in `measurements/`)",
        ),
    ):
        if any(
            str(e.config.size) == sz and e.config.format_widths() == width
            for e in report.rtl_entries
        ):
            continue
        lines.append(
            f"| {sz} | {width} | `{sched}` | {tw} | {_clean_cell(label)} | `rtl` | `N/A` | "
            f"missing | missing/missing | `missing` | missing | `unknown` | `missing` | none | {_clean_cell(note)} |"
        )
    lines.append("")
    lines.append(
        f"The selected implementation's SDF smoke verdict at `{report.postroute.smoke_corner}` "
        f"is **{report.postroute.smoke_verdict}** (`{SDF_SMOKE_SOURCE}`)."
    )
    lines.append("")

    lines.append(
        "## 5. Model overflow-range amplitude sweep (distinct from fixed-vector overflow counts)"
    )
    lines.append("")
    lines.append(
        "- **Comparison reference**: `sim.overflow_range` stepped amplitude sweep (`fraction of full scale`, "
        "largest fraction below first overflowing step), separate from the zero-overflow component count on "
        "the four fixed spec vector sets (`random50`, `random70`, `tone50`, `tone90`).\n"
        "- **Units**: `fraction of full scale` (dimensionless); **Corner**: `N/A` (cornerless model simulation)."
    )
    lines.append("")
    lines.append(
        "| Size | In/Out (b) | Stage widths | Tw (b) | Schedule | Stage | Corner | "
        "Sweep | Random max no-ovf (FS) | Random first ovf (FS / stage / bound) | Random seeds | "
        "Tone max no-ovf (FS) | Tone first ovf (FS / stage / bound) | Tone stimulus | "
        "Design revision | Recorded param sha256 | Source & locator | Notes |"
    )
    lines.append("|" + "---|" * 18)
    for e in report.overflow_range_entries:
        rnd_first = f"{_fmt_opt_float(e.random_first_overflow, 2)} / {e.random_first_stage or 'none'} / {e.random_bound or 'unknown'}"
        tone_first = (
            f"{'none' if e.tone_first_overflow is None else f'{e.tone_first_overflow:.2f}'} / "
            f"{e.tone_first_stage or 'none'} / {e.tone_bound or 'unknown'}"
        )
        lines.append(
            f"| {e.config.format_size()} | {e.config.format_widths()} | "
            f"`{e.config.format_schedule()}` | {e.config.format_twiddle()} | "
            f"{_clean_cell(e.schedule_label)} | `{e.evidence_stage}` | `{e.corner}` | "
            f"{_clean_cell(e.sweep_desc)} | {_fmt_opt_float(e.random_max_no_overflow, 2)} | "
            f"{_clean_cell(rnd_first)} | {_clean_cell(e.random_seeds_desc)} | "
            f"{_fmt_opt_float(e.tone_max_no_overflow, 2)} | {_clean_cell(tone_first)} | "
            f"{_clean_cell(e.tone_stimulus_desc)} | {_clean_cell(e.design_revision)} | "
            f"`{_short_sha(e.recorded_param_sha256)}` | "
            f"`{e.source_path}`#{_clean_cell(e.locator)} | {_clean_cell(e.notes)} |"
        )
    if not any(e.config == SELECTED_256_CONFIG for e in report.overflow_range_entries):
        lines.append(
            f"| 256 | 16/16 | `{SELECTED_256_CONFIG.format_schedule()}` | 16 | "
            "selected (0006, 256-pt) | `model (amplitude sweep)` | `N/A` | "
            "missing | missing | missing | missing | missing | missing | missing | "
            "`unknown` | `missing` | none | missing (source missing or rejected) |"
        )
    for sz, sched, label in (
        ("64", "17,18,19,20,21,22", "placeholder (64-pt)"),
        ("1024", "17,18,19,20,21,22,23,24,25,26", "placeholder (1024-pt)"),
    ):
        lines.append(
            f"| {sz} | 16/16 | `{sched}` | 16 | {label} | `model (amplitude sweep)` | `N/A` | "
            "missing | missing | missing | missing | missing | missing | missing | `unknown` | `missing` | none | "
            "no committed amplitude-sweep record |"
        )
    lines.append("")

    lines.append("## 6. Physical verification, timing, area and power")
    lines.append("")
    lines.extend(_postroute_section(report.postroute))
    lines.append("")

    lines.append("### 6.2 Pre-route synthesis area and leakage context")
    lines.append("")
    lines.append(
        "| Context | Synthesized top | Schedule (stage widths and twiddle bits) | "
        "Stage | Corner | Clock target | Cells (`count`) | Total area (`um^2`) | "
        "Sequential area (`um^2`) | SRAM macros (`count`) | Leakage power (`nW`) | "
        "Design revision | Source & locator | Notes |"
    )
    lines.append("|" + "---|" * 14)
    for s in report.synth_entries:
        cells = "missing" if s.instance_count is None else str(s.instance_count)
        macros = "missing" if s.macro_count is None else str(s.macro_count)
        schedule = (
            f"`{s.config.format_schedule()}` (tw={s.config.format_twiddle()})"
            if s.config is not None
            else "unknown"
        )
        lines.append(
            f"| {_clean_cell(s.label)} | `{_clean_cell(s.top)}` | {schedule} | "
            f"`{s.evidence_stage}` | `{s.corner}` | "
            f"{_clean_cell(s.clock_target)} | {cells} | {_fmt_opt_float(s.area_um2, 4)} | "
            f"{_fmt_opt_float(s.sequential_area_um2, 4)} | {macros} | "
            f"{_fmt_opt_float(s.leakage_power_nw, 4)} | {_clean_cell(s.design_revision)} | "
            f"`{s.source_path}`#{_clean_cell(s.locator)} | {_clean_cell(s.notes)} |"
        )
    lines.append("")

    lines.append("### 6.3 Pre-route STA timing and power context")
    lines.append("")
    all16_by_corner = {
        e.corner: e
        for e in report.sta_entries
        if e.report_label == "baseline (16 corners)"
    }
    signoff3_by_corner = {
        e.corner: e
        for e in report.sta_entries
        if e.report_label == "baseline (3 signoff corners)"
    }
    signoff3_matches_all16 = bool(
        all16_by_corner
        and signoff3_by_corner.keys() == set(SIGNOFF_CORNERS)
        and all(
            c in all16_by_corner
            and s
            == replace(
                all16_by_corner[c],
                report_label=s.report_label,
                source_path=s.source_path,
                locator=s.locator,
            )
            for c, s in signoff3_by_corner.items()
        )
    )
    if signoff3_matches_all16:
        signoff_note = (
            "The 3-corner signoff report (`timing/fft256.sta.report.json`) matches the "
            "three binding signoff rows of `timing/fft256.sta.all-corners.report.json`."
        )
    elif signoff3_by_corner and all16_by_corner:
        signoff_note = (
            "The 3-corner signoff report (`timing/fft256.sta.report.json`) differs from "
            "`timing/fft256.sta.all-corners.report.json` and is listed separately below."
        )
    elif signoff3_by_corner:
        signoff_note = (
            "The available rows from `timing/fft256.sta.report.json` are listed below."
        )
    else:
        signoff_note = (
            "No corner records from `timing/fft256.sta.report.json` are available."
        )
    if report.sta_entries:
        conditions = {
            e.report_label: (
                f"- {e.report_label} uses `{e.top}` with clock period "
                f"{_fmt_opt_float(e.clock_period_ns, 3, ' ns')} (`{e.clock_mode}`), "
                f"geometry `{e.geometry_source}`, SPEF `{e.spef_path or 'unrecorded'}`."
            )
            for e in report.sta_entries
        }
        lines.extend(conditions.values())
        lines.append("")
        lines.append(
            f"{signoff_note} See `timing/README.md` for the timing limitations of the recorded netlists."
        )
    else:
        lines.append("No pre-route STA corner records available.")
    lines.append("")
    lines.append(
        "| Report | Stage | Corner | Role | Timing status | Worst setup slack (`ns`) | "
        "Worst hold slack (`ns`) | Derived Fmax (`MHz`) | Estimated power (`mW`) | "
        "Power basis | Setup / hold violations | Unconstrained endpoints | Design revision | Source & locator |"
    )
    lines.append("|" + "---|" * 14)
    for st in report.sta_entries:
        if signoff3_matches_all16 and st.report_label == "baseline (3 signoff corners)":
            continue
        role = "binding signoff" if st.binding_signoff else "shipped (non-binding)"
        sv = "missing" if st.setup_violations is None else str(st.setup_violations)
        hv = "missing" if st.hold_violations is None else str(st.hold_violations)
        lines.append(
            f"| {_clean_cell(st.report_label)} | `{st.evidence_stage}` | `{st.corner}` | "
            f"{role} | `{st.timing_status}` | {_fmt_signed_float(st.worst_slack_ns, 3)} | "
            f"{_fmt_signed_float(st.worst_hold_slack_ns, 5)} | {_fmt_opt_float(st.fmax_mhz, 4)} | "
            f"{_fmt_opt_float(st.estimated_power_mw, 3)} | "
            f"{_clean_cell(st.power_basis) if st.estimated_power_mw is not None else 'missing'} | "
            f"{sv} / {hv} | {_fmt_opt_float(st.unconstrained_endpoints, 0)} | {_clean_cell(st.design_revision)} | "
            f"`{st.source_path}`#{_clean_cell(st.locator)} |"
        )
    lines.append("")

    lines.append("## 7. Missing or rejected sources")
    lines.append("")
    observed_sweep_names = {
        e.schedule_label
        for e in report.model_entries
        if e.source_path == SCHEDULE_SWEEP_SOURCE and e.worst_sqnr.kind != "missing"
    }
    missing_sweep_names = SWEEP_CONFIGS_BY_NAME.keys() - observed_sweep_names
    if missing_sweep_names:
        names = ", ".join(f"`{name}`" for name in sorted(missing_sweep_names))
        lines.append(
            f"Sweep candidates without usable model SQNR in `{SCHEDULE_SWEEP_SOURCE}` "
            f"({len(missing_sweep_names)} of {len(SWEEP_CONFIGS_BY_NAME)}): {names}."
        )
        lines.append("")
    if not (report.missing_sources or report.rejections or missing_sweep_names):
        lines.append("All expected committed source records are present.")
    else:
        if report.missing_sources:
            lines.append("### Missing sources")
            lines.append("")
            lines.append("| Missing source path | Expected coverage role |")
            lines.append("|---|---|")
            for m in report.missing_sources:
                lines.append(f"| `{m.path}` | {_clean_cell(m.role)} |")
            lines.append("")
        if report.rejections:
            lines.append(
                "### Rejected sources (excluded from intended configuration coverage)"
            )
            lines.append("")
            lines.append(
                "| Source & locator | Intended configuration | Observed configuration | Rejection reason |"
            )
            lines.append("|---|---|---|---|")
            for r in report.rejections:
                lines.append(
                    f"| `{_clean_cell(r.source)}` | {_clean_cell(r.intended)} | "
                    f"{_clean_cell(r.observed)} | {_clean_cell(r.reason)} |"
                )
    lines.append("")

    lines.append(
        "## 8. Remaining gaps before supporting T1 item 8 (`manifests/design-evidence-tiers.md`)"
    )
    lines.append("")
    lines.append(
        "Per `manifests/design-evidence-tiers.md` (T1 item 8: Characterization report), a digital block "
        "requires one aggregated, current artifact summarizing per-spec-row performance across conditions "
        "(including Fmax, area, and power across the corner set, not just functional pass/fail) tied to "
        "current evidence records. Before `manifests/sky130-dsp-fft.json` can cite item 8:"
    )
    lines.append("")
    rtl_fail_summary = (
        "; ".join(
            e.failure_summary() for e in report.rtl_entries if e.bit_exact is False
        )
        or "no failed RTL record loaded"
    )
    missing_overflow_sweep = sweep_configs - {
        e.config for e in report.overflow_range_entries
    }
    sweep_gap = (
        f"{len(missing_rtl_sweep)} of {len(sweep_configs)} sweep configurations lack RTL records "
        f"and {len(missing_overflow_sweep)} of {len(sweep_configs)} lack amplitude-sweep records"
    )
    lines.append(
        f"1. **Applicable ratified spec rows**: `spec/fft-rows.json` is still `{report.spec_status}` (unratified), "
        "so all thresholds are provisional; `area-budget` has no numeric budget set; no `power` spec row exists yet; "
        "and the FIR (`fir-taps`, `fir-coefficient-width`, `fir-coefficient-load`, `fir-options`) and "
        "`control-interface` rows currently have no evidence."
    )
    rtl_sizes = {e.config.size for e in report.rtl_entries if e.bit_exact is True}
    size_gaps = []
    for size, role in ((64, "fallback"), (1024, "stretch")):
        lacks = ["selected schedule"]
        if size not in rtl_sizes:
            lacks.append("RTL bit-exact record")
        if not any(e.config.size == size for e in report.overflow_range_entries):
            lacks.append("amplitude overflow-range sweep")
        size_gaps.append(f"`{size}`-point {role} lacks: {', '.join(lacks)}")
    lines.append(
        "2. **Missing configuration and condition coverage**: "
        + "; ".join(size_gaps + _width_gaps(report))
        + f"; {sweep_gap} in `measurements/`; "
        f"historical failed evidence preserved: {rtl_fail_summary}; and `#159` owns the full "
        "`klt functional-verification` RTL and zero-delay gate-level reports."
    )
    lines.append(
        f"3. **Post-route timing and power**. {_postroute_setup_summary(report.postroute)} "
        "Post-route Fmax, activity-driven power and a passing SDF-annotated functional comparison remain missing."
    )
    lines.append(
        "4. **Manifest citation and signoff verdict**: `manifests/sky130-dsp-fft.json` item 8 is currently "
        f"`{'cited' if report.manifest_item8_cited else 'uncited'}`; the item 8 generic evidence envelope and "
        "refreshed `manifests/sky130-dsp-fft.signoff.json` await spec ratification and the remaining functional and physical evidence."
    )
    lines.append("")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m sim.characterization",
        description="Generate or verify the reproducible FFT characterization evidence table.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (default: repo root)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--write",
        nargs="?",
        const=DEFAULT_OUTPUT,
        type=Path,
        help="Write the generated Markdown table to PATH (default: measurements/fft-characterization.md)",
    )
    mode.add_argument(
        "--check",
        nargs="?",
        const=DEFAULT_OUTPUT,
        type=Path,
        help="Verify PATH matches a fresh regeneration byte-for-byte (default: measurements/fft-characterization.md)",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()

    rendered = render_markdown(root)
    if args.write is not None:
        out_path = args.write if args.write.is_absolute() else root / args.write
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(rendered.encode("utf-8"))
        return 0

    if args.check is not None:
        target = args.check if args.check.is_absolute() else root / args.check
        if not target.is_file():
            print(f"error: {target} does not exist", file=sys.stderr)
            return 1
        if target.read_bytes() != rendered.encode("utf-8"):
            print(
                f"error: {target} differs from a fresh regeneration; run "
                "`python3 -m sim.characterization --write measurements/fft-characterization.md`",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {target} matches fresh regeneration byte-for-byte")
        return 0

    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
