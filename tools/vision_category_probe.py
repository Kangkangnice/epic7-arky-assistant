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
from auto_game_unified.games.epic7.evidence.achievement import SHARED_TEXT_ANCHORS
from auto_game_unified.games.epic7.shared_text import corroborate_text_candidate
from auto_game_unified.tools.vision_baseline import ROOT, _digest, _inside, _profile, _read_cases

MANIFEST = ROOT / "tests" / "fixtures" / "vision_category_cases.json"

# Literal labels are test metadata sourced from the route evidence descriptions.
# This is not a runtime fallback whitelist. The already inspected holdout is
# explicitly development data in this retrospective second experiment.
_LITERAL_LABELS = {
    ("achievement", "reward_title"): SHARED_TEXT_ANCHORS["reward_title"],
    ("arena", "battle_start"): "战斗开始",
    ("arena", "confirm"): "确认",
    ("world_boss", "manage_support_team"): "管理辅助队伍",
    ("world_boss", "support_reward_popup"): "世界首领辅助队伍奖励",
    ("tower", "card_hint"): "请选择装置后按下决定装置按钮",
    ("tower", "card_decide"): "决定装置",
    ("tower", "team_battle_start"): "战斗开始",
    ("tower", "prepare_title"): "准备战斗",
    ("tower", "result_clear"): "CLEAR",
    ("penguin_purchase", "quantity_title"): "购买商品",
    ("penguin_purchase", "nest_item_name"): "企鹅巢穴",
    ("penguin_purchase", "complete_title"): "企鹅成长完成！",
    ("sanctuary", "forest_row"): "精灵之森",
    ("sanctuary", "forest_title"): "精灵之森",
    ("sanctuary", "popup_close"): "点击关闭",
}


def summarize_corroboration(rows: list[dict]) -> dict:
    summary = {}
    for split in ("calibration", "holdout", "transfer"):
        group = [r for r in rows if r["split"] == split]
        summary[split] = {
            "counts": dict(Counter(outcome(r["expected"], r["corroborated_truth"]) for r in group)),
            "ocr_attempts": sum(r["ocr_attempted"] for r in group),
            "ocr_accepted": sum(r["ocr_attempted"] and r["corroborated_truth"] is True for r in group),
        }
    return {
        "scope": "retrospective development on previously inspected data, not fresh holdout",
        "production_approved": False,
        "summary": summary,
    }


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
    for split in ("calibration", "holdout", "transfer"):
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
    validation = [summary["holdout"]["proposed"]]
    if summary["transfer"]["cases"]:
        validation.append(summary["transfer"]["proposed"])
    summary["candidate_classification_pass"] = (
        threshold is not None and summary["holdout"]["new_hits"] > 0
        and all(counts.get("TP", 0) > 0 and counts.get("TN", 0) > 0
                and not any(counts.get(key, 0) for key in ("FP", "FN", "UNKNOWN_POSITIVE", "UNKNOWN_NEGATIVE"))
                for counts in validation)
    )
    summary["production_approved"] = False
    return summary


def evaluate(manifest: Path, root: Path = ROOT, *, transfer_manifest: Path | None = None) -> dict:
    cases = _read_cases(manifest)
    if transfer_manifest is not None:
        transfer = _read_cases(transfer_manifest)
        if any(c["split"] != "holdout" for c in transfer):
            raise ValueError("Additional transfer cases must all be held out")
        if {c["route"] for c in cases} & {c["route"] for c in transfer}:
            raise ValueError("Transfer routes must be separate from all previous routes")
        if {c["id"] for c in cases} & {c["id"] for c in transfer}:
            raise ValueError("Duplicate case ID across manifests")
        cases.extend(dict(c, split="transfer") for c in transfer)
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
                atom.visual_kind not in (VisualKind.TEXT, VisualKind.COMPOSITE)
                or (route, key) not in _LITERAL_LABELS or atom.cardinality != "single"
                or atom.match_mode != matcher.MATCH_MODE_RAW or atom.alt_template_paths
            ):
                raise ValueError(f"Not a labelled single raw atom with text: {route}/{key}")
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
                "literal": _LITERAL_LABELS[(route, key)],
                "ocr_attempted": False, "corroborated_truth": native_truth,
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
            row["corroborated_truth"] = row["proposed_truth"]
            if row["proposed_truth"] is True and scan.best is not None:
                row["ocr_attempted"] = True
                confirmed = corroborate_text_candidate(
                    screen, template, atom.region, row["literal"], atom.reference_size, scan.best,
                )
                # No readable literal is UNKNOWN, not a proved negative.
                row["corroborated_truth"] = True if confirmed is not None else None
    return {
        "schema": 1, "category": VisualKind.TEXT.value, "representation": matcher.MATCH_MODE_SMOOTH,
        "manifest_sha256": _digest(manifest),
        "transfer_manifest_sha256": _digest(transfer_manifest) if transfer_manifest else None,
        "fit": fit, "summary": summarize(rows, limit),
        "corroboration_trial": summarize_corroboration(rows),
        "scope": "Retrospective candidate classification only; no live, exact point or action approval",
        "rows": rows,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--transfer-manifest", type=Path, help="Additional independent routes; never used to fit")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    report = evaluate(args.manifest, transfer_manifest=args.transfer_manifest)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "fit": report["fit"], "summary": report["summary"],
        "corroboration_trial": report["corroboration_trial"],
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
