"""Read-only evidence from actual popup text ladders; never apply a gate."""
from collections import Counter, defaultdict
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.games.epic7 import global_popups


GAPS = (0.1, 0.2, 0.3, 0.4, 0.5)
ORIGINAL = global_popups._locate_text
NATIVE = matcher.find_best_template
FALLBACK = matcher.locate_with_fallback
FUNCTIONS = (
    matcher._legacy_best_match_with_fallback, matcher.best_match_with_fallback,
    matcher._template_search, matcher._prepare, matcher.best_match,
    cv2.resize, cv2.GaussianBlur, cv2.matchTemplate, cv2.minMaxLoc,
)
MAX_ROWS = 200000


def fingerprint(image):
    digest = hashlib.sha256(repr((image.shape, image.dtype.str)).encode())
    digest.update(np.ascontiguousarray(image).data)
    return digest.hexdigest()


def frozen(match):
    if match is None:
        return None
    if type(match) is not matcher.Match or not math.isfinite(match.score):
        return {"invalid": True}
    return {"score": match.score, "center": match.center, "scale": match.scale}


def classify(attempts, winner, threshold, scales):
    """Separate raw positives, actual fallback rescues and true ladder negatives."""
    if not attempts or attempts[0]["mode"] != matcher.MATCH_MODE_RAW or attempts[0]["scale"] != 1:
        return "unclassified"
    if any(not isinstance(a["match"], dict) or "score" not in a["match"] for a in attempts):
        return "unclassified"
    first = attempts[0]["match"]
    if first["score"] >= threshold:
        return "native_positive" if len(attempts) == 1 and winner == first else "unclassified"
    if [(a["mode"], a["scale"]) for a in attempts[1:]] != [
        (matcher.MATCH_MODE_SMOOTH, scale) for scale in scales if scale != 1
    ]:
        return "unclassified"
    # Reconstruct the actual legacy highest finite score / first-on-tie choice.
    best = max((a["match"] for a in attempts), key=lambda m: m["score"])
    expected = best if best["score"] >= threshold else None
    if winner != expected:
        return "unclassified"
    return "rescue" if winner is not None else "ladder_negative"


class Audit:
    def __init__(self, sink):
        self.sink = sink
        self.total = Counter()
        self.groups = defaultdict(Counter)
        self.rescues = []
        self.scopes = set()

    def safe(self):
        return (
            matcher.find_best_template is NATIVE
            and global_popups.locate_with_fallback is FALLBACK
            and matcher.locate_with_fallback is FALLBACK
            and FUNCTIONS == (
                matcher._legacy_best_match_with_fallback, matcher.best_match_with_fallback,
                matcher._template_search, matcher._prepare, matcher.best_match,
                cv2.resize, cv2.GaussianBlur, cv2.matchTemplate, cv2.minMaxLoc,
            )
            and matcher._MATCH_POLICY.get() is None
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
            and "" not in matcher.SMOOTH_FALLBACK_ANCHORS
            and "" not in matcher.SCALE_FALLBACK_ANCHORS
        )

    def locate(self, node, caller, screen, template, threshold, region=None, *,
               reference_size=None, mode=matcher.MATCH_MODE_RAW):
        self.total["calls"] += 1
        opts = dict(region=region, reference_size=reference_size, mode=mode)
        backend = matcher.active_backend()
        if not (
            self.safe() and backend == "pc" and mode == matcher.MATCH_MODE_RAW
            and type(screen) is np.ndarray and type(template) is np.ndarray
            and screen.dtype == template.dtype == np.uint8
            and screen.ndim == template.ndim == 3
            and screen.shape[2] == template.shape[2] == 3
            and screen.size and template.size
            and type(threshold) in (int, float) and math.isfinite(threshold)
            and 0 <= threshold <= 1
        ):
            self.total["bypassed"] += 1
            return ORIGINAL(screen, template, threshold, **opts)
        attempts = []

        def observed(*args, **kwargs):
            start = perf_counter()
            result = NATIVE(*args, **kwargs)
            attempts.append({
                "mode": kwargs.get("mode", matcher.MATCH_MODE_RAW),
                "scale": float(kwargs.get("template_scale", 1.0)),
                "match": frozen(result),
                "seconds": perf_counter() - start,
            })
            return result

        # A real call runs the complete original path, including all its
        # configured scale attempts. No action or score is altered.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(matcher, "find_best_template", observed)
            winner = ORIGINAL(screen, template, threshold, **opts)
        label = classify(attempts, frozen(winner), threshold, matcher.TEXT_FALLBACK_SCALES)
        self.total[label] += 1
        if self.total["rows"] >= MAX_ROWS:
            raise RuntimeError("Popup evidence row budget exhausted; not a complete audit")
        key = (caller, fingerprint(template), region, reference_size, float(threshold))
        group = self.groups[key]
        group[label] += 1
        self.scopes.add(node)
        row = {
            "node": node, "caller": caller, "backend": backend,
            "frame": fingerprint(screen), "frame_shape": screen.shape,
            "template": key[1], "template_shape": template.shape,
            "region": region, "reference_size": reference_size,
            "threshold": threshold, "winner": frozen(winner),
            "attempts": attempts, "classification": label,
        }
        if label in ("rescue", "ladder_negative"):
            first = attempts[0]["match"]["score"]
            row["native_gap"] = threshold - first
            for gap in GAPS:
                if first < threshold - gap:
                    for counts in (group, self.total):
                        counts[f"skip_calls_{gap}"] += 1
                        counts[f"skip_attempts_{gap}"] += len(attempts) - 1
                        counts[f"lost_positive_{gap}"] += int(label == "rescue")
        if label == "rescue":
            self.rescues.append({k: row[k] for k in (
                "node", "caller", "template", "frame", "threshold", "native_gap", "winner",
            )})
        self.sink.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.total["rows"] += 1
        return winner

    def report(self):
        return {
            "counts": dict(self.total), "nodes": sorted(self.scopes),
            "groups": [
                {"caller": key[0], "template": key[1], "region": key[2],
                 "reference_size": key[3], "threshold": key[4], "counts": dict(counts)}
                for key, counts in self.groups.items()
            ],
            "rescues": self.rescues,
            "warning": "Observed legacy outcomes, not independent real-world ground truth; no gate applied.",
        }


@pytest.fixture(scope="session")
def popup_audit():
    output = Path(os.environ["EPIC7_POPUP_EVIDENCE"])
    output.mkdir(parents=True, exist_ok=True)
    with (output / "attempts.jsonl").open("w", encoding="utf-8") as sink:
        audit = Audit(sink)
        yield audit
    report = audit.report()
    (output / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                        encoding="utf-8")
    print("[popup-evidence] " + json.dumps({
        "counts": report["counts"], "groups": len(report["groups"]),
        "nodes": len(report["nodes"]), "rescues": len(report["rescues"]),
    }), flush=True)


@pytest.fixture(autouse=True)
def _record_actual_popup_calls(request, popup_audit):
    def locate(*args, **kwargs):
        caller = inspect.currentframe().f_back.f_code.co_name
        return popup_audit.locate(request.node.nodeid, caller, *args, **kwargs)

    if global_popups._locate_text is not ORIGINAL:
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(global_popups, "_locate_text", locate)
        yield
