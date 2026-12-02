"""Independent checks for the offline baseline; no game input."""
import json

import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.visual_evidence import AtomEvidence
from auto_game_unified.tools import vision_baseline as audit


def test_confusion_counts_do_not_treat_unlabelled_as_negative():
    assert audit._classify(True, True) == "TP"
    assert audit._classify(True, False) == "FN"
    assert audit._classify(False, True) == "FP"
    assert audit._classify(False, False) == "TN"
    assert audit._classify(None, True) == "UNKNOWN"
    assert audit._classify(False, None) == "UNKNOWN"


def test_candidate_preserves_raw_hit_and_restores_backend(monkeypatch):
    rng = np.random.default_rng(7)
    template = rng.integers(0, 256, (19, 23, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (70, 90, 3), dtype=np.uint8)
    screen[20:39, 30:53] = template
    atom = AtomEvidence("new_control", "fake.png", (0, 0, 90, 70),
                        0.90, reference_size=(90, 70))
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "emulator")
    for strategy in audit.STRATEGIES:
        hit = audit._candidate(atom, screen, template, strategy)
        assert hit is not None and hit.score >= 0.99
        assert hit.center == (41, 29)
        assert matcher.ACTIVE_BACKEND == "emulator"
    assert atom.threshold == 0.90


def test_stress_is_deterministic_and_keeps_real_frame_unchanged():
    image = np.arange(40 * 60 * 3, dtype=np.uint8).reshape(40, 60, 3)
    first = list(audit._variants(image, True))
    second = list(audit._variants(image, True))
    assert len(first) == 5
    assert first[0][0] == "real"
    assert np.array_equal(first[0][1], image)
    for (name, frame), (name2, frame2) in zip(first, second, strict=True):
        assert name == name2
        assert frame.shape == image.shape
        assert np.array_equal(frame, frame2)


def test_seed_labels_reference_existing_fixtures_and_keep_whole_route_holdout():
    cases = audit._read_cases(audit.MANIFEST)
    assert {c["route"] for c in cases if c["split"] == "holdout"} == {"world_boss", "tower"}
    assert {c["source_backend"] for c in cases} >= {"pc", "unknown"}
    for case in cases:
        assert (audit.ROOT / "tests" / "fixtures" / case["frame"]).is_file()


def test_manifest_rejects_cross_split_frame_reuse(tmp_path):
    cases = audit._read_cases(audit.MANIFEST)
    cases[-1]["frame"] = cases[0]["frame"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"schema": 1, "cases": cases}), encoding="utf-8")
    with pytest.raises(ValueError, match="Same frame"):
        audit._read_cases(path)


def test_inventory_uses_ast_and_ignores_comments_and_strings(tmp_path):
    folder = tmp_path / "core"
    folder.mkdir()
    (folder / "example.py").write_text(
        '# find_template()\ntext = "is_pc()"\nmatcher.find_template(a, b, 0.9)\nmatcher.best_match(a, b)\n',
        encoding="utf-8",
    )
    assert audit.inventory(tmp_path) == [
        {"file": "core/example.py", "line": 3, "call": "find_template"},
        {"file": "core/example.py", "line": 4, "call": "best_match"},
    ]


def test_manifest_path_cannot_escape_fixture_root(tmp_path):
    with pytest.raises(ValueError, match="escapes"):
        audit._inside(tmp_path, "../other.png")


def test_seed_profiles_use_actual_shared_template_layout():
    root = audit.ROOT / "games" / "epic7" / "templates"
    for route in ("arena", "world_boss", "hero", "tower"):
        profile = audit._profile(route, root)
        assert profile.template_root is not None
        missing = [
            relative for atom in profile.atoms.values()
            for relative in (atom.template_path, *atom.alt_template_paths)
            if (atom.required or relative != atom.template_path)
            and not (profile.template_root / relative).is_file()
        ]
        assert missing == []


def test_candidate_trace_retains_strategy_scale_and_score():
    rng = np.random.default_rng(9)
    template = rng.integers(0, 256, (15, 17, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (60, 80, 3), dtype=np.uint8)
    screen[10:25, 20:37] = template
    atom = AtomEvidence("example", "fake.png", (0, 0, 80, 60),
                        0.9, reference_size=(80, 60))
    trace = []
    result = audit._candidate(atom, screen, template, "smooth_scale", trace)
    assert result is not None
    assert len(trace) == 1  # The native success must not pay for fallback.
    assert trace[0]["mode"] == atom.match_mode
    assert trace[0]["match"]["score"] >= 0.99


def test_candidate_group_uses_shared_alternative_not_just_primary():
    rng = np.random.default_rng(100)
    primary = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    alternative = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (80, 100, 3), dtype=np.uint8)
    screen[35:51, 20:38] = alternative
    atom = AtomEvidence("variant", "primary.png", (0, 0, 100, 80),
                        0.95, reference_size=(100, 80),
                        alt_template_paths=("alternative.png",))
    trace = []
    assert audit._candidate(atom, screen, primary, "native").score < atom.threshold
    hit = audit._candidate_group(
        atom, screen,
        [(primary, "primary", "primary.png"), (alternative, "alt", "alternative.png")],
        "native", trace,
    )
    assert hit is not None and hit.score >= atom.threshold
    assert hit.center == (29, 43)
    assert [row["template"] for row in trace] == ["primary.png", "alternative.png"]


def test_session_group_disagrees_when_alternatives_point_to_different_targets():
    rng = np.random.default_rng(8)
    a = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    b = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (80, 100, 3), dtype=np.uint8)
    screen[5:21, 10:28] = a
    screen[50:66, 70:88] = b
    atom = AtomEvidence("variant", "a.png", (0, 0, 100, 80),
                        0.95, reference_size=(100, 80))
    items = [(a, "a", "a.png"), (b, "b", "b.png")]
    assert audit._candidate_group(atom, screen, items, "native", []) is not None
    assert audit._candidate_group(atom, screen, items, "session_native", []) is None


def test_inventory_includes_root_entry(tmp_path):
    (tmp_path / "main.py").write_text("set_active_backend('pc')\n", encoding="utf-8")
    assert audit.inventory(tmp_path) == [
        {"file": "main.py", "line": 1, "call": "set_active_backend"}
    ]


def test_session_group_rejects_unknown_alternative_even_with_other_positive():
    rng = np.random.default_rng(28)
    template = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (80, 100, 3), dtype=np.uint8)
    screen[10:26, 20:38] = template
    constant = np.full_like(template, 255)
    atom = AtomEvidence("variant", "a.png", (0, 0, 100, 80),
                        0.95, reference_size=(100, 80))
    assert audit._candidate_group(
        atom, screen, [(template, "a", "a.png"), (constant, "b", "b.png")],
        "session_native", [],
    ) is None

def test_production_template_response_maps_are_owned_by_matcher():
    direct = [row for row in audit.inventory(audit.ROOT) if row["call"] == "matchTemplate"]
    assert direct
    assert {row["file"] for row in direct} == {"core/matcher.py"}

def test_ocr_constructor_is_owned_by_shared_engine_provider():
    calls = [row for row in audit.inventory(audit.ROOT) if row["call"] == "RapidOCR"]
    assert calls
    assert {row["file"] for row in calls} == {"core/vision_ocr.py"}

def test_migrated_strict_profiles_do_not_depend_on_legacy_fallback_lists():
    from auto_game_unified.games.epic7.evidence.penguin_purchase import build_penguin_purchase_evidence
    from auto_game_unified.games.epic7.evidence.pet_adoption import build_pet_adoption_evidence
    from auto_game_unified.games.epic7.evidence.sanctuary import build_sanctuary_evidence

    root = audit.ROOT / "games" / "epic7" / "templates"
    for profile in (
        build_penguin_purchase_evidence(root / "penguin_purchase"),
        build_sanctuary_evidence(root / "sanctuary"),
        build_pet_adoption_evidence(root / "pet_adoption"),
    ):
        assert profile.strict_native
        assert not (set(profile.atoms) & (matcher.SMOOTH_FALLBACK_ANCHORS | matcher.SCALE_FALLBACK_ANCHORS))

def test_session_group_trace_is_serializable_for_all_three_truth_values():
    rng = np.random.default_rng(309)
    template = rng.integers(0, 256, (14, 18, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (80, 120, 3), dtype=np.uint8)
    screen[30:44, 50:68] = template
    atom = AtomEvidence("control", "fake.png", (0, 0, 120, 80), 0.95,
                        reference_size=(120, 80))
    for image, expected in (
        (template, "PRESENT"),
        (rng.integers(0, 256, template.shape, dtype=np.uint8), "ABSENT"),
        (np.full_like(template, 255), "UNKNOWN"),
    ):
        trace = []
        audit._candidate_group(atom, screen, [(image, "digest", "fake.png")],
                               "session_native", trace)
        restored = json.loads(json.dumps(trace, allow_nan=False))
        assert restored[0]["attempts"][0]["truth"] == expected
