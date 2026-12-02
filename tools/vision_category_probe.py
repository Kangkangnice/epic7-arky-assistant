"""Read-only, route-separated calibration of an independent smooth-text threshold.

No runtime policy is loaded from this report. Only explicit historical labels
are eligible; no fitting on held-out routes, no synthetic data, no guessed
negative from a page's absence. Exact point and full action validation remain
separate gates.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import json
import math
from pathlib import Path

from auto_game_unified.core import matcher
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.tools.vision_baseline import ROOT, _digest, _inside, _profile, _read_cases

MANIFEST = ROOT / "tests" / "fixtures" / "vision_category_cases.json"


def fit_threshold(rows: list[dict]) -> dict:
    """Propose a midpoint solely from real calibration samples, never holdout."""
    train = [r for r in rows if r["split"] == "calibration"]
    valid = all(
        r["smooth_score"] is not None and math.isfinite(r["smooth_score"]) for r in train
    )
    positives = [r for r in train if r["expected"] is True]
    negatives = [r for r in train if r["expected"] is False]
    result = {
        "positive_count": len(positives), "negative_count": len(negatives),
        "positive_routes": sorted({r["route"] for r in positives}),
        "negative_routes": sorted({r["route"] for r in negatives}),
        "positive_floor": None, "negative_ceiling": None,
        "proposed_threshold": None, "reason": "insufficient_calibration",
    }
    if (
        not valid or len(result["positive_routes"]) < 2 or len(result["negative_routes"]) < 2
        or not positives or not negatives
    ):
        return result
    positive_floor = min(r["smooth_score"] for r in positives)
    negative_ceiling = max(r["smooth_score"] for r in negatives)
    result.update(positive_floor=positive_floor, negative_ceiling=negative_ceiling)
    if negative_ceiling >= positive_floor or positive_floor <= 0:
        result["reason"] = "overlapping_scores"
        return result
    threshold = (max(0.0, negative_ceiling) + positive_floor) / 2
    result.update(proposed_threshold=threshold, reason="calibration_separated")
    return result


def scan_truth(scan: matcher.CandidateScan, threshold: float) -> bool | None:
    if scan.rejection is not None or scan.best is None or not math.isfinite(scan.best.score):
        return None
    return scan.best.score >= threshold


def outcome(expected: bool, actual: bool | None) -> str:
    if actual is None:
        return "UNKNOWN_POSITIVE" if expected else "UNKNOWN_NEGATIVE"
    return ("TP" if actual else "FN") if expected else ("FP" if actual else "TN")


def summarize(rows: list[dict], threshold: float | None) -> dict:
    summary = {}
    for split in ("calibration", "holdout"):
        selection = [r for r in rows if r["split"] == split]
        native = Counter(outcome(r["expected"], r["native_truth"]) for r in selection)
        proposed = Counter(outcome(r["expected"], r["proposed_truth"]) for r in selection)
        summary[split] = {
            "native": dict(native), "proposed": dict(proposed),
            "cases": len(selection),
            "new_hits": sum(r["native_truth"] is False and r["proposed_truth"] is True for r in selection),
            "new_false_hits": sum(
                r["expected"] is False and r["native_truth"] is not True and r["proposed_truth"] is True
                for r in selection
            ),
        }
    holdout = summary["holdout"]["proposed"]
    summary["candidate_classification_pass"] = bool(
        threshold is not None and holdout.get("TP", 0) and holdout.get("TN", 0)
        and not any(holdout.get(key, 0) for key in ("FP", "FN", "UNKNOWN_POSITIVE", "UNKNOWN_NEGATIVE"))
        and summary["holdout"]["new_hits"] > 0
    )
    summary["production_approved"] = False
    return summary


def evaluate(manifest: Path, root: Path = ROOT) -> dict:
    cases = _read_cases(manifest)
    fixture_root = root / "tests" / "fixtures"
    template_root = root / "games" / "epic7" / "templates"
    routes = {}
    frames = {}
    rows = []
    inputs = []
    for case in cases:
        route = case["route"]
        routes.setdefault(route, set()).add(case["split"])
        path = _inside(fixture_root, case["frame"])
        digest = _digest(path)
        previous = frames.setdefault(digest, case["split"])
        if previous != case["split"]:
            raise ValueError("Same frame content across category splits")
        screen = matcher.load_template(str(path))
        profile = _profile(route, template_root)
        for key, expected in case["atoms"].items():
            if type(expected) is not bool:
                raise ValueError("Category probe requires explicit boolean labels")
            atom = profile.atom(key)
            if (
                atom.visual_kind is not VisualKind.TEXT or atom.cardinality != "single"
                or atom.match_mode != matcher.MATCH_MODE_RAW or atom.alt_template_paths
            ):
                raise ValueError(f"Not a declared single raw-text atom: {route}/{key}")
            template_path = (profile.template_root / atom.template_path).resolve()
            if not template_path.is_relative_to(template_root.resolve()):
                raise ValueError("Category template outside shared tree")
            template = matcher.load_template(str(template_path))
            args = (screen, template)
            geometry = {"region": atom.region, "reference_size": atom.reference_size}
            native = matcher.scan_unique_template(*args, atom.threshold, **geometry)
            smooth = matcher.scan_unique_template(
                *args, 1.0, **geometry, mode=matcher.MATCH_MODE_SMOOTH,
            )
            native_truth = scan_truth(native, atom.threshold)
            rows.append({
                "id": case["id"], "route": route, "split": case["split"],
                "source_backend": case["source_backend"], "frame": case["frame"],
                "frame_sha256": digest, "atom": key, "evidence": case["evidence"],
                "template_sha256": _digest(template_path), "expected": expected,
                "native_threshold": atom.threshold, "native": asdict(native),
                "native_truth": native_truth, "smooth_measurement": asdict(smooth),
                "smooth_score": smooth.best.score if smooth.rejection is None and smooth.best is not None else None,
                "proposed_truth": native_truth, "proposed": None,
            })
            # Keep only fixture/template identity, not extra full-screen arrays.
            inputs.append((path, template_path, atom))
    if any(len(splits) != 1 for splits in routes.values()):
        raise ValueError("Category calibration and holdout must be whole-route separated")
    fit = fit_threshold(rows)
    limit = fit["proposed_threshold"]
    if limit is not None:
        for row, (frame_path, template_path, atom) in zip(rows, inputs, strict=True):
            # Existing native hit and native ambiguity stay authoritative.
            if row["native_truth"] is not False:
                continue
            screen = matcher.load_template(str(frame_path))
            template = matcher.load_template(str(template_path))
            scan = matcher.scan_unique_template(
                screen, template, limit, region=atom.region,
                reference_size=atom.reference_size, mode=matcher.MATCH_MODE_SMOOTH,
            )
            row["proposed"] = asdict(scan)
            row["proposed_truth"] = scan_truth(scan, limit)
    return {
        "schema": 1, "category": VisualKind.TEXT.value, "representation": matcher.MATCH_MODE_SMOOTH,
        "manifest_sha256": _digest(manifest), "fit": fit, "summary": summarize(rows, limit),
        "scope": "Retrospective candidate classification only; no live, exact point or action approval",
        "rows": rows,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    report = evaluate(args.manifest)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"fit": report["fit"], "summary": report["summary"]}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
