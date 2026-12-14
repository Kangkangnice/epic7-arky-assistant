"""Read-only visual baseline: labelled fixtures, explicit unknowns and strategy comparisons.

Run from the repository parent:
    python -m auto_game_unified.tools.vision_baseline --report auto_game_unified/runtime_logs/vision_baseline.json
    Add --stress to compare deterministic synthetic perturbations.

This is an offline experiment, not a click authorizer or a release gate.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.core.visual_evidence import AtomObservation, EvidenceTruth
from auto_game_unified.core.vision_session import Anchor, VisionSession, combine_native_readings, read_profile_atom

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "fixtures" / "vision_baseline.json"
STRATEGIES = (
    "native", "legacy_emulator", "legacy_pc", "smooth", "scale",
    "smooth_scale", "white_mask", "session_native",
)
CALL_NAMES = frozenset({
    "find_best_template", "find_template", "find_all_templates", "scan_unique_template",
    "best_match_with_fallback", "locate_with_fallback", "best_match", "matchTemplate",
    "measure_template_score", "scan_competing_templates", "scan_repeated_templates",
    "find_exact_text", "read_opponent_points", "read_period_countdown", "RapidOCR",
    "get_ocr_engine", "run_ocr", "is_pc", "set_active_backend",
    "resolve_template_dir", "resolve_template", "TemplateDir",
})


def inventory(root: Path) -> list[dict]:
    """Syntactic call-site inventory, not a resolved runtime call graph."""
    rows = []
    paths = set(root.glob("*.py"))
    for folder in ("core", "games", "desktop", "desktop_qt", "packaging"):
        # 打包产物（packaging/build、packaging/dist）里有整份源码副本，
        # 不是本仓库的调用点；扫进来会让「所有权」断言凭空多出一堆文件。
        paths.update(
            path
            for path in (root / folder).rglob("*.py")
            if not {"build", "dist"} & set(path.relative_to(root).parts)
        )
    for path in sorted(paths):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = (
                    node.func.id if isinstance(node.func, ast.Name)
                    else node.func.attr if isinstance(node.func, ast.Attribute)
                    else ""
                )
                if name in CALL_NAMES:
                    rows.append({"file": path.relative_to(root).as_posix(),
                                 "line": node.lineno, "call": name})
    return sorted(rows, key=lambda r: (r["file"], r["line"], r["call"]))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes data root: {relative}")
    return path


def _profile(route: str, template_root: Path):
    # Explicit seed profiles; expand from the caller audit, not guessed names.
    if route == "achievement":
        from auto_game_unified.games.epic7.evidence.achievement import build_achievement_evidence
        return build_achievement_evidence(template_root / route)
    if route == "arena":
        from auto_game_unified.games.epic7.evidence.arena import build_arena_evidence
        return build_arena_evidence(template_root)
    if route == "world_boss":
        from auto_game_unified.games.epic7.evidence.world_boss import build_world_boss_evidence
        return build_world_boss_evidence(template_root / "world_boss")
    if route == "tower":
        from auto_game_unified.games.epic7.evidence.tower import build_tower_evidence
        return build_tower_evidence(template_root / "tower")
    if route == "hero":
        from auto_game_unified.games.epic7.evidence.hero_synthesis import build_hero_evidence
        return build_hero_evidence(template_root)
    if route == "blacksmith":
        from auto_game_unified.games.epic7.evidence.blacksmith import build_blacksmith_evidence
        return build_blacksmith_evidence(template_root / route)
    if route == "penguin_purchase":
        from auto_game_unified.games.epic7.evidence.penguin_purchase import build_penguin_purchase_evidence
        return build_penguin_purchase_evidence(template_root / route)
    if route == "sanctuary":
        from auto_game_unified.games.epic7.evidence.sanctuary import build_sanctuary_evidence
        return build_sanctuary_evidence(template_root / route)
    raise ValueError(f"No audited profile adapter for {route}")


def _variants(screen: np.ndarray, stress: bool):
    yield "real", screen
    if stress:
        # Fixed operations; these are stress hypotheses, not simulated PC truth.
        yield "synthetic_blur", cv2.GaussianBlur(screen, (3, 3), 0.65)
        yield "synthetic_dim", np.clip(
            screen.astype(np.float32) * 0.90, 0, 255
        ).astype(np.uint8)
        height, width = screen.shape[:2]
        for factor in (0.98, 1.02):
            matrix = cv2.getRotationMatrix2D((width / 2, height / 2), 0, factor)
            yield f"synthetic_scale_{factor}", cv2.warpAffine(
                screen, matrix, (width, height), flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )


def _candidate(atom, screen, template, strategy, trace=None):
    """Use the authoritative matcher. All strategies retain the original threshold."""
    def locate(mode, scale=1.0):
        result = matcher.find_best_template(
            screen, template, region=atom.region,
            reference_size=atom.reference_size, mode=mode, template_scale=scale,
        )
        if trace is not None:
            trace.append({"mode": mode, "scale": scale, "match": None if result is None else asdict(result)})
        return result

    if strategy == "session_native":
        # Native single-target session only. No category is approved in production.
        anchor = Anchor(template, atom.region, atom.threshold, atom.reference_size, atom.match_mode)
        if atom.cardinality == "repeated":
            presence = VisionSession().observe_presence(screen, anchor)
            if trace is not None:
                trace.append({"presence": presence.truth.value, "attempt": asdict(presence.attempt)})
            # The score is retained for evaluation only, not a click permission.
            return presence.attempt.match if presence.truth is not EvidenceTruth.UNKNOWN else None
        observation = VisionSession().observe(screen, anchor)
        if trace is not None:
            trace.append({"session": asdict(observation)})
        if observation.candidate is not None:
            return observation.candidate
        if observation.rejection == "category_not_approved" and observation.attempts:
            return observation.attempts[0].match  # explicit native negative
        return None  # ambiguity or degenerate evidence must remain UNKNOWN
    if strategy.startswith("legacy_"):
        with matcher.matching_backend(strategy.removeprefix("legacy_")):
            result = matcher.best_match_with_fallback(
                atom.key, screen, template, atom.threshold, region=atom.region,
                reference_size=atom.reference_size, mode=atom.match_mode,
            )
            if trace is not None:
                trace.append({"mode": strategy, "scale": None if result is None else result.scale,
                              "match": None if result is None else asdict(result)})
            return result
    first = locate(atom.match_mode)
    if strategy == "native" or (first is not None and first.score >= atom.threshold):
        return first
    if strategy == "smooth":
        attempts = [(matcher.MATCH_MODE_SMOOTH, 1.0)]
    elif strategy == "white_mask":
        attempts = [(matcher.MATCH_MODE_WHITE_MASK, 1.0)]
    elif strategy in ("scale", "smooth_scale"):
        attempts = [(atom.match_mode, s) for s in matcher.SCALE_FALLBACK_STEPS]
        if strategy == "smooth_scale":
            attempts += [(matcher.MATCH_MODE_SMOOTH, s)
                         for s in (1.0, *matcher.SCALE_FALLBACK_STEPS)]
    else:
        raise ValueError(f"Unknown strategy: {strategy}")
    best = first
    for mode, scale in attempts:
        result = locate(mode, scale)
        if result is not None and math.isfinite(result.score) and (
            best is None or not math.isfinite(best.score) or result.score > best.score
        ):
            best = result
    return best


def _candidate_group(atom, screen, items, strategy, trace):
    """Evaluate every declared template variant, including mandatory alternatives.

    Old visual profiles use any-candidate presence semantics. The new unique
    target experiment keeps uncertainty for conflicting positive locations and
    missing observations; it does not silently interpret them as absence.
    """
    if strategy == "session_native":
        readings = tuple(read_profile_atom(screen, atom, template) for template, _, _ in items)
        for (_template, digest, relative), reading in zip(items, readings, strict=True):
            detail = asdict(reading)
            detail["truth"] = reading.truth.value
            trace.append({"template": relative, "sha256": digest, "attempts": [detail]})
        group = combine_native_readings(
            readings, (screen.shape[1], screen.shape[0]), atom.reference_size,
            cardinality=atom.cardinality,
        )
        if group.truth is EvidenceTruth.UNKNOWN:
            return None
        if group.selected_index is not None:
            return readings[group.selected_index].attempt.match
        return max(
            (r.attempt.match for r in readings if r.attempt.match is not None),
            key=lambda r: r.score, default=None,
        )
    results = []
    for template, digest, relative in items:
        attempts = []
        match = _candidate(atom, screen, template, strategy, attempts)
        trace.append({"template": relative, "sha256": digest, "attempts": attempts})
        results.append(match)
    valid = [r for r in results if r is not None and math.isfinite(r.score)]
    if not valid:
        return None
    return max(valid, key=lambda r: r.score)


def _classify(expected, observed):
    if expected is None or observed is None:
        return "UNKNOWN"
    if type(expected) is not bool or type(observed) is not bool:
        raise ValueError("Expected boolean or null")
    return "TP" if expected and observed else (
        "FN" if expected else "FP" if observed else "TN"
    )


def _read_cases(manifest: Path):
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or not data.get("cases"):
        raise ValueError("Expected non-empty schema 1 manifest")
    ids = set()
    seen_frames = {}
    route_splits = defaultdict(set)
    for case in data["cases"]:
        if case["id"] in ids:
            raise ValueError(f"Duplicate case: {case['id']}")
        ids.add(case["id"])
        if case["split"] not in ("calibration", "holdout"):
            raise ValueError("Invalid split")
        route_splits[case["route"]].add(case["split"])
        previous = seen_frames.setdefault(case["frame"], case["split"])
        if previous != case["split"]:
            raise ValueError("Same frame in calibration and holdout")
        if case["source_backend"] not in ("pc", "emulator", "unknown"):
            raise ValueError("Invalid source_backend")
        if not case["evidence"].strip():
            raise ValueError("Missing label provenance")
        if not case.get("atoms") and not case.get("pages"):
            raise ValueError("Case has no labels")
        if any(type(v) is not bool and v is not None for v in case.get("atoms", {}).values()):
            raise ValueError("Invalid atom label")
        if any(v not in ("SAFE", "UNSAFE", "UNKNOWN", "NOT_SAFE", None) for v in case.get("pages", {}).values()):
            raise ValueError("Invalid page label")
    if not any(splits == {"holdout"} for splits in route_splits.values()):
        raise ValueError("At least one route must be held out entirely")
    return data["cases"]


def evaluate(manifest: Path, root: Path = ROOT, *, stress: bool = False) -> dict:
    fixture_root = root / "tests" / "fixtures"
    template_root = root / "games" / "epic7" / "templates"
    cases = _read_cases(manifest)
    rows = []
    summaries = defaultdict(Counter)
    errors = []
    frame_hashes = {}
    profiles = {}
    for case in cases:
        route = case["route"]
        if route not in profiles:
            profiles[route] = _profile(route, template_root)
        profile = profiles[route]
        unknown_keys = set(case.get("atoms", {})) - set(profile.atoms)
        unknown_pages = set(case.get("pages", {})) - {p.key for p in profile.pages}
        if unknown_keys or unknown_pages:
            raise ValueError(f"Unknown labels in {case['id']}: {unknown_keys | unknown_pages}")
        frame_path = _inside(fixture_root, case["frame"])
        frame_hash = _digest(frame_path)
        previous = frame_hashes.setdefault(frame_hash, case["split"])
        if previous != case["split"]:
            raise ValueError("Identical frame content across splits")
        screen = matcher.load_template(str(frame_path))
        templates = {}
        for key, atom in profile.atoms.items():
            items = []
            relative_paths = (atom.template_path, *atom.alt_template_paths)
            for relative in relative_paths:
                path = (profile.template_root / relative).resolve()
                if not path.is_relative_to(template_root.resolve()) or (
                    "pc" in [p.casefold() for p in path.relative_to(template_root.resolve()).parts]
                ):
                    raise ValueError(f"Not a shared template: {path}")
                try:
                    items.append((matcher.load_template(str(path)), _digest(path), relative))
                except FileNotFoundError:
                    if atom.required or relative != atom.template_path:
                        errors.append({"case": case["id"], "missing_required": key,
                                       "template": relative})
            # A missing mandatory candidate cannot be treated as a negative.
            if len(items) == len(relative_paths):
                templates[key] = items
        for origin, image in _variants(screen, stress):
            for strategy in STRATEGIES:
                observations = {}
                atom_rows = {}
                start = perf_counter()
                for key, atom in profile.atoms.items():
                    item = templates.get(key)
                    match = None
                    attempts = []
                    if item is not None:
                        try:
                            match = _candidate_group(atom, image, item, strategy, attempts)
                        except (RuntimeError, cv2.error, ValueError) as exc:
                            errors.append({"case": case["id"], "atom": key,
                                           "origin": origin, "strategy": strategy,
                                           "error": str(exc)})
                    score = None if match is None or not math.isfinite(match.score) else match.score
                    observed = None if item is None or score is None else score >= atom.threshold
                    observations[key] = AtomObservation(
                        key=key, template=atom.template_path, config=profile.config_path,
                        region=atom.region, reference_size=atom.reference_size,
                        threshold=atom.threshold, observed=observed is True,
                        score=score, center=None if match is None else match.center,
                        scale=None if match is None else match.scale,
                    )
                    expected = case.get("atoms", {}).get(key)
                    outcome = _classify(expected, observed)
                    summaries[(route, case["split"], case["source_backend"], origin, strategy, "atom")][outcome] += 1
                    atom_rows[key] = {
                        "expected": expected, "observed": observed, "outcome": outcome,
                        "template_sha256": None if item is None else item[0][1],
                        "candidate_templates": [] if item is None else [
                            {"path": p, "sha256": digest} for _, digest, p in item
                        ],
                        "observation": asdict(observations[key]), "attempts": attempts,
                    }
                # A missing observation is not proof that a forbidden overlay is absent.
                # Do not evaluate page contracts from an incomplete evidence vector.
                complete = all(row["observed"] is not None for row in atom_rows.values())
                page_states = profile.evaluate_pages(observations) if complete else {}
                page_rows = {}
                for key, expected in case.get("pages", {}).items():
                    actual = page_states[key].value if key in page_states else None
                    outcome = "UNKNOWN" if expected is None or actual is None else (
                        "AGREE" if expected == actual or (expected == "NOT_SAFE" and actual != "SAFE") else
                        "FALSE_SAFE" if actual == "SAFE" else "MISMATCH"
                    )
                    summaries[(route, case["split"], case["source_backend"], origin, strategy, "page")][outcome] += 1
                    page_rows[key] = {"expected": expected, "actual": actual, "outcome": outcome}
                rows.append({
                    "id": case["id"], "route": route, "split": case["split"],
                    "frame": case["frame"], "frame_sha256": frame_hash,
                    "source_backend": case["source_backend"], "evidence": case["evidence"],
                    "origin": origin, "strategy": strategy,
                    "elapsed_ms": (perf_counter() - start) * 1000,
                    "atoms": atom_rows, "pages": page_rows,
                })
    return {
        "schema": 1, "manifest_sha256": _digest(manifest),
        "scope": "shared profile visual experiments; candidate/page observations only; not action or live acceptance",
        "timing_note": "shared matcher caches may be warm; not a cold-start performance benchmark",
        "inventory": inventory(root),
        "summary": [
            dict(zip(("route", "split", "source_backend", "origin", "strategy", "level"), key, strict=True),
                 counts=dict(counts))
            for key, counts in sorted(summaries.items())
        ],
        "errors": errors, "rows": rows,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--stress", action="store_true")
    args = parser.parse_args(argv)
    report = evaluate(args.manifest, stress=args.stress)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"comparisons={len(report['rows'])} call_sites={len(report['inventory'])} errors={len(report['errors'])}")
    for row in report["summary"]:
        print(json.dumps(row, ensure_ascii=True))
    # Candidate false positives are reported, not silently treated as a passing release.
    return 2 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
