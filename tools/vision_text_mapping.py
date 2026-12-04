"""Replay a common static-text locator without connecting it to runtime routes."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_session import (
    Anchor, Attempt, NativeAtomReading, VisionSession, combine_native_readings,
)
from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth, VisualKind
from auto_game_unified.games.epic7 import shared_text
from auto_game_unified.games.epic7.evidence.craft_equipment import build_craft_equipment_evidence
from auto_game_unified.games.epic7.evidence.expedition import build_expedition_evidence
from auto_game_unified.games.epic7.evidence.knights_donation import build_knights_donation_evidence
from auto_game_unified.games.epic7.evidence.labyrinth_stone import build_labyrinth_stone_evidence
from auto_game_unified.games.epic7.evidence.moonlight_theater import build_moonlight_evidence
from auto_game_unified.games.epic7.evidence.pet_adoption import build_pet_adoption_evidence
from auto_game_unified.games.epic7.evidence.story import build_story_evidence
from auto_game_unified.tools.vision_baseline import ROOT, _digest, _inside, _read_cases


MANIFEST = ROOT / "tests" / "fixtures" / "vision_text_mapping.json"
TRANSFER_MANIFEST = MANIFEST.with_stem("vision_text_mapping_transfer")
_PROFILE_BUILDERS = {
    "craft_equipment": build_craft_equipment_evidence,
    "expedition": build_expedition_evidence,
    "knights_donation": build_knights_donation_evidence,
    "labyrinth_stone": build_labyrinth_stone_evidence,
    "moonlight_theater": build_moonlight_evidence,
    "pet_adoption": build_pet_adoption_evidence,
    "story": build_story_evidence,
}


def _matched_region(screen, atom, template, candidate):
    """Convert the template footprint back to the declared OCR coordinate space."""
    frame_height, frame_width = screen.shape[:2]
    ref_width, ref_height = atom.reference_size
    width = max(1, round(template.shape[1] * candidate.scale))
    height = max(1, round(template.shape[0] * candidate.scale))
    x, y = candidate.center
    left = round(x * ref_width / frame_width) - width // 2
    top = round(y * ref_height / frame_height) - height // 2
    roi_x, roi_y, roi_width, roi_height = atom.region
    right = min(left + width, roi_x + roi_width, ref_width)
    bottom = min(top + height, roi_y + roi_height, ref_height)
    left = max(left, roi_x)
    top = max(top, roi_y)
    return left, top, right - left, bottom - top


def observe_text(
    screen: np.ndarray, atom: AtomEvidence, template: np.ndarray, literal: str,
) -> NativeAtomReading:
    """Return a measured text candidate in frame coordinates, with no action authority."""
    if not literal.strip():
        raise ValueError("A literal text declaration is required")
    if (
        matcher.active_backend() != "pc"
        or atom.match_mode != matcher.MATCH_MODE_RAW
        or atom.visual_kind not in (VisualKind.TEXT, VisualKind.NATIVE)
        or atom.cardinality != "single"
        or atom.alt_template_paths
    ):
        return shared_text.read_text_backed_atom(screen, atom, template)

    anchor = Anchor(template, atom.region, atom.threshold, atom.reference_size, atom.match_mode)
    native = VisionSession().read_native_atom(screen, anchor)
    if native.truth is not EvidenceTruth.ABSENT:
        return native

    readings = []
    for scale in matcher.TEXT_FALLBACK_SCALES:
        scan = matcher.scan_unique_template(
            screen, template, atom.threshold, region=atom.region,
            reference_size=atom.reference_size, mode=matcher.MATCH_MODE_SMOOTH,
            template_scale=scale,
        )
        attempt = Attempt(
            matcher.MATCH_MODE_SMOOTH, scale, scan.best, scan.alternative,
            scan.rejection, atom.threshold,
        )
        if scan.rejection or scan.best is None:
            return NativeAtomReading(EvidenceTruth.UNKNOWN, attempt)
        candidate = scan.best if scan.best.score >= atom.threshold else None
        truth = EvidenceTruth.PRESENT if candidate else EvidenceTruth.ABSENT
        readings.append(NativeAtomReading(truth, attempt, candidate))

    height, width = screen.shape[:2]
    group = combine_native_readings(tuple(readings), (width, height), atom.reference_size)
    if group.truth is EvidenceTruth.UNKNOWN:
        return NativeAtomReading(group.truth, replace(readings[0].attempt, rejection=group.rejection))
    if group.selected_index is None or group.candidate is None:
        return native
    reading = readings[group.selected_index]
    matched_region = _matched_region(screen, atom, template, group.candidate)
    # Read the target by itself first. The wider ROI may help when OCR needs context.
    regions = (matched_region, atom.region) if matched_region != atom.region else (atom.region,)
    for region in regions:
        if shared_text.corroborate_text_candidate(
            screen, template, region, literal, atom.reference_size, group.candidate,
        ) is not None:
            return reading
    return NativeAtomReading(
        EvidenceTruth.UNKNOWN, replace(reading.attempt, rejection="literal_not_confirmed"),
    )


def _outcome(reading: NativeAtomReading, bounds, frame_size, reference_size) -> str:
    if reading.truth is EvidenceTruth.UNKNOWN:
        return "UNKNOWN_POSITIVE" if bounds else "UNKNOWN_NEGATIVE"
    if reading.truth is EvidenceTruth.ABSENT:
        return "FN" if bounds else "TN"
    if bounds is None:
        return "FP"
    if reading.candidate is None:
        return "WRONG_POINT"
    x, y = reading.candidate.center
    x *= reference_size[0] / frame_size[0]
    y *= reference_size[1] / frame_size[1]
    left, top, width, height = bounds
    return "TP" if left <= x < left + width and top <= y < top + height else "WRONG_POINT"


def _timed_read(reader, *args):
    # Isolate ROI memoization without charging model initialization to either reader.
    shared_text._read_region.cache_clear()
    start = perf_counter()
    reading = reader(*args)
    return reading, (perf_counter() - start) * 1000


def _summary(rows):
    result = {}
    for method in ("baseline", "candidate"):
        timings = sorted(row[f"{method}_ms"] for row in rows)
        result[method] = {
            "counts": dict(Counter(row[f"{method}_outcome"] for row in rows)),
            "median_ms": round(median(timings), 2),
            "p95_ms": round(timings[math.ceil(len(timings) * 0.95) - 1], 2),
        }
    result["recovered"] = [row["id"] for row in rows if
                           row["candidate_outcome"] == "TP" and row["baseline_outcome"] != "TP"]
    result["lost"] = [row["id"] for row in rows if
                      row["baseline_outcome"] == "TP" and row["candidate_outcome"] != "TP"]
    result["reading_changes"] = sum(not row["unchanged"] for row in rows)
    return result


def evaluate(manifest: Path = MANIFEST) -> dict:
    fixture_root = ROOT / "tests" / "fixtures"
    template_root = ROOT / "games" / "epic7" / "templates"
    previous = [case for old in ("vision_category_cases.json", "vision_text_transfer.json")
                for case in _read_cases(fixture_root / old)]
    previous_routes = {case["route"] for case in previous}
    previous_frames = {_digest(_inside(fixture_root, case["frame"])) for case in previous}
    if manifest == TRANSFER_MANIFEST:
        regression = json.loads(MANIFEST.read_text(encoding="utf-8"))["cases"]
        previous_routes.update(case["route"] for case in regression)
        previous_frames.update(case["sha256"] for case in regression)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    cases = data["cases"]
    if data["schema"] != 1 or not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Invalid text mapping manifest")
    profiles = {route: _PROFILE_BUILDERS[route](template_root / route)
                for route in {case["route"] for case in cases}}
    engine_ready = shared_text.get_ocr_engine(single_threaded=True) is not None
    groups: dict[str, list[dict]] = {}
    for case in cases:
        route = case["route"]
        frame = _inside(fixture_root, case["frame"])
        if route in previous_routes or case["sha256"] in previous_frames or _digest(frame) != case["sha256"]:
            raise ValueError(f"Overlapping or changed holdout frame: {case['id']}")
        profile = profiles[route]
        atom = profile.atom(case["atom"])
        template_path = (profile.template_root / atom.template_path).resolve()
        if not template_path.is_relative_to(template_root.resolve()):
            raise ValueError(f"Template outside shared tree: {case['id']}")
        screen = matcher.load_template(str(frame))
        template = matcher.load_template(str(template_path))
        frame_size = (screen.shape[1], screen.shape[0])
        source = case["source_backend"]
        modes = ("pc", "emulator") if source == "unknown" else (source,)
        for backend in modes:
            with matcher.matching_backend(backend):
                base, base_ms = _timed_read(shared_text.read_text_backed_atom, screen, atom, template)
                result, result_ms = _timed_read(observe_text, screen, atom, template, case["literal"])
            expected = case["expected_bounds"]
            group = backend if source != "unknown" else f"unknown_as_{backend}"
            groups.setdefault(group, []).append({
                **case, "replay_backend": backend, "template_sha256": _digest(template_path),
                "search_region": atom.region, "reference_size": atom.reference_size,
                "frame_size": frame_size, "baseline": asdict(base), "candidate": asdict(result),
                "unchanged": base == result,
                "baseline_outcome": _outcome(base, expected, frame_size, atom.reference_size),
                "candidate_outcome": _outcome(result, expected, frame_size, atom.reference_size),
                "baseline_ms": round(base_ms, 3), "candidate_ms": round(result_ms, 3),
            })
    summary = {key: _summary(rows) for key, rows in groups.items()}
    return {
        "manifest_sha256": _digest(manifest), "cases": len(cases),
        "unique_frames": len({case["sha256"] for case in cases}),
        "ocr_ready": engine_ready,
        "timings": "Per anchor with empty OCR ROI cache. Excludes loading frames and model initialization.",
        "summary": summary, "groups": groups,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    report = {"regression": evaluate(), "holdout": evaluate(TRANSFER_MANIFEST)}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=lambda item: item.value),
                           encoding="utf-8")
    print(json.dumps({key: result["summary"] for key, result in report.items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
