"""Offline ROI calibration; never change the shipped stamina evidence or actions."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
from time import perf_counter

from PIL import Image
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.games.epic7 import stamina, story, repeat
from auto_game_unified.games.epic7.template_paths import resolve_template_dir


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = (1982, 1132)
POSITIVE_NAMES = frozenset({
    "stamina_popup_live_20260809.png",
    "stamina_popup_after_start_live_20260815.png",
    "stamina_popup_pc_live_20261101.png",
})


def candidate_region(original, hits, padding=96):
    """Union the measured template extents, add margin, clip to old region."""
    if not hits:
        raise ValueError("No measured positive template extent")
    x, y, w, h = original
    left = max(x, min(hit[0] for hit in hits) - padding)
    top = max(y, min(hit[1] for hit in hits) - padding)
    right = min(x + w, max(hit[2] for hit in hits) + padding)
    bottom = min(y + h, max(hit[3] for hit in hits) + padding)
    if right <= left or bottom <= top:
        raise ValueError("Invalid calibration bounds")
    return left, top, right - left, bottom - top


def load(path):
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"))[:REFERENCE[1], :REFERENCE[0]].copy()


def machines():
    root = ROOT / "games" / "epic7" / "templates"
    result = {}
    for backend in ("pc", "emulator"):
        directory = resolve_template_dir(root, backend)
        with matcher.matching_backend(backend):
            result[(backend, "story")] = story.StoryStateMachine(
                story.build_story_templates(directory / "story"), pc_rules=backend == "pc")
            result[(backend, "repeat")] = repeat.RepeatStateMachine(
                repeat.build_repeat_templates(directory / "repeat"))
    return result


def with_region(machine, region):
    # Independent machine configuration, not a global monkeypatch.
    import copy

    candidate = copy.copy(machine)
    candidate._REGIONS = dict(machine._REGIONS, stamina_popup=region)
    if isinstance(machine, story.StoryStateMachine):
        profile = machine._vision_profile
        atoms = dict(profile.atoms)
        atoms["stamina_popup"] = replace(atoms["stamina_popup"], region=region)
        candidate._vision_profile = replace(profile, atoms=atoms)
    return candidate


def read(machine, screen, backend):
    start = perf_counter()
    with matcher.matching_backend(backend):
        hit = machine._locate(screen, "stamina_popup")
    seconds = perf_counter() - start
    if hit is not None and not math.isfinite(hit.score):
        raise ValueError("Non-finite stamina match")
    return hit, seconds


def extent(machine, hit):
    h, w = machine.templates.stamina_popup.shape[:2]
    w = max(1, math.ceil(w * max(1.0, hit.scale)))
    h = max(1, math.ceil(h * max(1.0, hit.scale)))
    x, y = hit.center
    return x - w // 2, y - h // 2, x + (w + 1) // 2, y + (h + 1) // 2


def relation(before, after):
    if before is None and after is None:
        return "both_absent"
    if before is None:
        return "new_positive"
    if after is None:
        return "lost_positive"
    if before.center != after.center or before.scale != after.scale:
        return "changed_location_or_scale"
    if before.score != after.score:
        return "changed_score"
    return "exact_positive"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or (output.exists() and any(output.iterdir())):
        parser.error("Use a new or empty output directory outside the checkout")
    output.mkdir(parents=True, exist_ok=True)
    # Measure real cold visual computation, not existing result-cache hits.
    matcher.MATCH_CACHE_ENABLED = False
    matcher._MATCH_CACHE.clear()
    subjects = machines()
    original = stamina.STAMINA_REGIONS["stamina_popup"]
    for machine in subjects.values():
        if machine.templates.stamina_popup is None or machine._REGIONS["stamina_popup"] != original:
            raise RuntimeError("Missing template or route ROI differs")
    files = []
    excluded = []
    for path in sorted((ROOT / "tests" / "fixtures").rglob("*.png")):
        with Image.open(path) as header:
            size = header.size
        # Route-specific cropping conventions are not generalized to arbitrary
        # non-reference captures. The known positives use the story crop.
        if size == REFERENCE or (path.name in POSITIVE_NAMES
                                 and size[0] >= REFERENCE[0] and size[1] >= REFERENCE[1]):
            files.append(path)
        else:
            excluded.append({"path": str(path.relative_to(ROOT)), "size": size})
    calibration = [path for path in files if path.name in POSITIVE_NAMES]
    if {path.name for path in calibration} != POSITIVE_NAMES:
        raise RuntimeError("Known stamina fixtures are missing")
    hits = []
    known = []
    for path in calibration:
        frame = load(path)
        for (backend, route), machine in subjects.items():
            hit, seconds = read(machine, frame, backend)
            known.append({"path": str(path.relative_to(ROOT)), "backend": backend,
                          "route": route, "match": None if hit is None else asdict(hit),
                          "seconds": seconds})
            if hit is not None:
                hits.append(extent(machine, hit))
    roi = candidate_region(original, hits)
    candidates = {key: with_region(machine, roi) for key, machine in subjects.items()}
    metadata = {"original": original, "candidate": roi,
                "template_shapes": {"/".join(key): list(m.templates.stamina_popup.shape)
                                    for key, m in subjects.items()},
                "calibration": known, "included": len(files), "excluded": excluded,
                "area_reduction": 1 - roi[2] * roi[3] / (original[2] * original[3]),
                "warning": "Reference comparison, not independently labelled real-world truth."}
    (output / "calibration.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    counters = {}
    durations = {}
    with (output / "comparisons.jsonl").open("w", encoding="utf-8") as sink:
        for index, path in enumerate(files):
            frame = load(path)
            for key, machine in subjects.items():
                backend, route = key
                group = "/".join(key)
                # Alternate order to reduce systematic warm-up bias.
                if index % 2:
                    after, b = read(candidates[key], frame, backend)
                    before, a = read(machine, frame, backend)
                else:
                    before, a = read(machine, frame, backend)
                    after, b = read(candidates[key], frame, backend)
                result = relation(before, after)
                counters.setdefault(group, Counter())[result] += 1
                timing = durations.setdefault(group, [0.0, 0.0])
                timing[0] += a
                timing[1] += b
                sink.write(json.dumps({"path": str(path.relative_to(ROOT)), "backend": backend,
                                       "route": route, "calibration": path in calibration,
                                       "before": None if before is None else asdict(before),
                                       "after": None if after is None else asdict(after),
                                       "relation": result, "original_seconds": a,
                                       "candidate_seconds": b}) + "\n")
            sink.flush()
            if (index + 1) % 50 == 0:
                print(f"[stamina-roi] {index + 1}/{len(files)}", flush=True)
    summary = {**metadata, "outcomes": counters, "seconds": durations,
               "note": "No production modification; observed equality is not authorization to narrow ROI."}
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("[stamina-roi-result] " + json.dumps({k: summary[k] for k in
          ("original", "candidate", "template_shapes", "included", "area_reduction",
           "outcomes", "seconds")}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
