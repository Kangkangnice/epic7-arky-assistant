import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_session import (
    Anchor, RepresentationRule, ViewportProfile, VisionSession, VisualKind, calibrate,
    read_profile_atom,
)
from auto_game_unified.core.visual_evidence import AtomEvidence


def _scene(scale=1.0):
    rng = np.random.default_rng(37)
    screen = rng.integers(0, 256, (160, 220, 3), dtype=np.uint8)
    anchors = []
    for x, y in ((10, 10), (120, 80)):
        template = rng.integers(0, 256, (40, 55, 3), dtype=np.uint8)
        resized = cv2.resize(
            template, (round(55 * scale), round(40 * scale)),
            interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC,
        )
        h, w = resized.shape[:2]
        screen[y:y + h, x:x + w] = resized
        anchors.append(Anchor(template, (x - 4, y - 4, 67, 52), 0.95, (220, 160)))
    return screen, tuple(anchors)


def test_calibration_uses_two_independent_anchors():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    assert profile.scale == pytest.approx(0.97)
    assert profile.anchor_count == 2
    assert calibrate(screen, anchors[:1]) is None
    assert calibrate(screen, (anchors[0], anchors[0])) is None


def test_native_fast_path_is_backend_independent(monkeypatch):
    screen, anchors = _scene()
    session = VisionSession()
    for backend in ("pc", "emulator"):
        monkeypatch.setattr(matcher, "ACTIVE_BACKEND", backend)
        observed = session.observe(screen, anchors[0], VisualKind.TEXT)
        assert observed.candidate is not None
        assert observed.candidate.center == (37, 30)
        assert observed.strategy == "native"
        assert len(observed.attempts) == 1


def test_unknown_category_and_uncalibrated_are_not_automatically_enabled():
    screen, anchors = _scene(0.97)
    assert VisionSession().observe(screen, anchors[0], VisualKind.TEXT).rejection == "category_not_approved"
    session = VisionSession(approved_kinds=frozenset({VisualKind.TEXT}))
    assert session.observe(screen, anchors[0], VisualKind.TEXT).rejection == "uncalibrated"


@pytest.mark.parametrize(("kind", "allowed", "variants", "expected"), [
    (VisualKind.TEXT, False, (), False),
    (VisualKind.COMPOSITE, True, (), True),
    (VisualKind.COMPOSITE, True, ("variant.png",), False),
])
def test_profile_text_retry_requires_its_own_policy(monkeypatch, kind, allowed, variants, expected):
    screen, (anchor, _) = _scene()
    atom = AtomEvidence(
        "button", "button.png", anchor.region, anchor.threshold,
        visual_kind=kind, text_fallback=allowed, alt_template_paths=variants,
    )

    original = VisionSession.read_native_atom

    def read_native(self, *args, cardinality, text_fallback):
        assert cardinality == "single"
        assert text_fallback is expected
        return original(self, *args, cardinality=cardinality, text_fallback=text_fallback)

    monkeypatch.setattr(VisionSession, "read_native_atom", read_native)
    from auto_game_unified.core.recognition_trace import recognition_scope
    with recognition_scope():
        read_profile_atom(screen, atom, anchor.template)


def test_calibrated_icon_candidate_preserves_threshold():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    session = VisionSession(profile, frozenset({VisualKind.ICON}))
    observation = session.observe(screen, anchors[0], VisualKind.ICON)
    assert observation.candidate is not None
    assert observation.candidate.score >= anchors[0].threshold
    assert observation.candidate.scale == 0.97
    assert observation.rejection is None
    assert all(a.mode == anchors[0].mode for a in observation.attempts)


def test_conflicting_candidate_positions_are_rejected(monkeypatch):
    screen, anchors = _scene()
    profile = ViewportProfile((220, 160), 1.0, (0.99, 1.0, 1.01), 2)
    session = VisionSession(
        profile, frozenset({VisualKind.TEXT}),
        representation_rules=(RepresentationRule(VisualKind.TEXT, 0.96, "synthetic-conflict"),),
    )
    def locate(*args, mode, template_scale, **kwargs):
        if mode == matcher.MATCH_MODE_RAW and template_scale == 1.0:
            return matcher.CandidateScan(matcher.Match((30, 30), 0.80, 1.0))
        center = (30, 30) if mode == matcher.MATCH_MODE_RAW else (65, 30)
        return matcher.CandidateScan(matcher.Match(center, 0.97, template_scale))
    monkeypatch.setattr(matcher, "scan_unique_template", locate)
    result = session.observe(screen, anchors[0], VisualKind.TEXT)
    assert result.candidate is None
    assert result.rejection == "candidate_conflict"


def test_calibration_disagreement_returns_unknown(monkeypatch):
    screen, anchors = _scene()
    def locate(_screen, template, _threshold, *, mode, template_scale, **kwargs):
        target = 0.97 if template is anchors[0].template else 1.03
        return matcher.CandidateScan(matcher.Match((30, 30), 0.99 if target == template_scale else 0.50, template_scale))
    monkeypatch.setattr(matcher, "scan_unique_template", locate)
    assert calibrate(screen, anchors) is None


def test_sessions_do_not_share_approval_or_calibration():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    approved = VisionSession(profile, frozenset({VisualKind.ICON}))
    unapproved = VisionSession(profile)
    assert approved.observe(screen, anchors[0], VisualKind.ICON).candidate is not None
    assert unapproved.observe(screen, anchors[0], VisualKind.ICON).candidate is None
    assert approved.observe(screen, anchors[0], VisualKind.ICON).candidate is not None


def test_two_distinct_identical_targets_are_unknown():
    rng = np.random.default_rng(11)
    template = rng.integers(0, 256, (20, 24, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (80, 120, 3), dtype=np.uint8)
    screen[10:30, 10:34] = template
    screen[45:65, 70:94] = template
    anchor = Anchor(template, (0, 0, 120, 80), 0.95, (120, 80))
    result = VisionSession().observe(screen, anchor)
    assert result.candidate is None
    assert result.rejection == "multiple_peaks"
    assert result.attempts[0].alternative is not None
    assert result.attempts[0].match is not None


@pytest.mark.parametrize("mode", (matcher.MATCH_MODE_RAW, matcher.MATCH_MODE_WHITE_MASK,
                                  matcher.MATCH_MODE_SMOOTH))
def test_constant_template_does_not_produce_false_perfect_match(mode):
    screen = np.zeros((40, 60, 3), dtype=np.uint8)
    template = np.full((10, 10, 3), 255, dtype=np.uint8)
    anchor = Anchor(template, (0, 0, 60, 40), 0.90, (60, 40), mode)
    result = VisionSession().observe(screen, anchor)
    assert result.candidate is None
    assert result.rejection == "uninformative_template"


def test_unique_scan_uses_same_roi_scale_and_score_as_legacy_match():
    screen, anchors = _scene(0.97)
    anchor = anchors[0]
    scan = matcher.scan_unique_template(
        screen, anchor.template, anchor.threshold, anchor.region,
        anchor.reference_size, mode=anchor.mode, template_scale=0.97,
    )
    legacy = matcher.find_best_template(
        screen, anchor.template, anchor.region, anchor.reference_size,
        mode=anchor.mode, template_scale=0.97,
    )
    assert scan.rejection is None
    assert scan.best == legacy


def test_session_preserves_existing_edge_clipped_roi():
    screen, anchors = _scene()
    original = anchors[1]
    clipped = Anchor(original.template, (116, 76, 120, 100),
                     original.threshold, original.reference_size)
    expected = matcher.find_best_template(
        screen, clipped.template, clipped.region, clipped.reference_size,
    )
    observation = VisionSession().observe(screen, clipped)
    assert observation.candidate == expected


def test_calibration_records_geometry_and_independent_scale_evidence():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    assert profile.frame_size == (220, 160)
    assert profile.anchor_scales == (0.97, 0.97)
    # Identical artwork in different locations is not independent evidence.
    from dataclasses import replace
    duplicate = replace(anchors[1], template=anchors[0].template)
    assert calibrate(screen, (anchors[0], duplicate)) is None


def test_calibrated_fallback_refuses_changed_viewport(monkeypatch):
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    session = VisionSession(profile, frozenset({VisualKind.ICON}))
    changed = cv2.resize(screen, (440, 320), interpolation=cv2.INTER_LINEAR)
    def locate(*args, **kwargs):
        return matcher.CandidateScan(matcher.Match((30, 30), 0.70))
    monkeypatch.setattr(matcher, "scan_unique_template", locate)
    result = session.observe(changed, anchors[0], VisualKind.ICON)
    assert result.candidate is None
    assert result.rejection == "viewport_changed"
    assert len(result.attempts) == 1


def test_calibration_rejects_scale_hypotheses_with_different_positions(monkeypatch):
    screen, anchors = _scene()
    def locate(*args, template_scale, **kwargs):
        center = (30, 30) if template_scale == 1.0 else (60, 30)
        return matcher.CandidateScan(matcher.Match(center, 0.98, template_scale))
    monkeypatch.setattr(matcher, "scan_unique_template", locate)
    assert calibrate(screen, anchors) is None


def test_calibration_uses_common_accepted_scale_not_identical_peak(monkeypatch):
    screen, anchors = _scene()
    def locate(_screen, template, _threshold, *, mode, template_scale, **kwargs):
        first = template is anchors[0].template
        scores = {1.0: 0.99 if first else 0.96, 1.02: 0.40 if first else 0.99}
        return matcher.CandidateScan(matcher.Match(
            (30, 30), scores.get(template_scale, 0.50), template_scale,
        ))
    monkeypatch.setattr(matcher, "scan_unique_template", locate)
    profile = calibrate(screen, anchors)
    assert profile is not None
    assert profile.scale == 1.0
    assert profile.common_scales == (1.0,)
    assert profile.anchor_scales == (1.0, 1.0)
    assert profile.anchor_peak_scales == (1.0, 1.02)


def test_repeated_presence_is_distinct_from_single_click_candidate():
    from auto_game_unified.core.visual_evidence import EvidenceTruth

    rng = np.random.default_rng(61)
    template = rng.integers(0, 256, (18, 22, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (70, 110, 3), dtype=np.uint8)
    screen[4:22, 8:30] = template
    screen[40:58, 75:97] = template
    anchor = Anchor(template, (0, 0, 110, 70), 0.95, (110, 70))
    session = VisionSession()
    assert session.observe(screen, anchor).candidate is None
    presence = session.observe_presence(screen, anchor)
    assert presence.truth is EvidenceTruth.PRESENT
    assert presence.attempt.rejection == "multiple_peaks"
    assert presence.attempt.alternative is not None
    assert not hasattr(presence, "candidate")
    single = session.read_native_atom(screen, anchor)
    repeated = session.read_native_atom(screen, anchor, cardinality="repeated")
    assert single.truth is EvidenceTruth.UNKNOWN and single.candidate is None
    assert repeated.truth is EvidenceTruth.PRESENT and repeated.candidate is None

def test_measured_session_does_not_search_unshared_peak_or_neighbor():
    screen, anchors = _scene(0.97)
    profile = ViewportProfile(
        (220, 160), 1.0, (1.0, 0.99), 2, (220, 160),
        anchor_scales=(1.0, 1.0), anchor_peak_scales=(1.0, 0.97),
        common_scales=(1.0,),
    )
    session = VisionSession(profile, frozenset({VisualKind.ICON}))
    result = session.observe(screen, anchors[0], VisualKind.ICON)
    assert result.candidate is None
    assert {attempt.scale for attempt in result.attempts} == {1.0}

def test_text_category_requires_separate_representation_threshold(monkeypatch):
    screen, anchors = _scene()
    anchor = anchors[0]
    profile = ViewportProfile(
        (220, 160), 1.0, (1.0,), 2, (220, 160), common_scales=(1.0,),
    )
    calls = []

    def scan(_screen, _template, threshold, *, mode, template_scale, **kwargs):
        calls.append((mode, threshold, template_scale))
        score = 0.80 if mode == matcher.MATCH_MODE_RAW else 0.97
        return matcher.CandidateScan(matcher.Match((30, 30), score, template_scale))

    monkeypatch.setattr(matcher, "scan_unique_template", scan)
    kinds = frozenset({VisualKind.TEXT})
    assert VisionSession(profile, kinds).observe(screen, anchor, VisualKind.TEXT).candidate is None
    assert calls == [(matcher.MATCH_MODE_RAW, 0.95, 1.0)]
    calls.clear()
    session = VisionSession(profile, kinds, representation_rules=(
        RepresentationRule(VisualKind.TEXT, 0.98, "synthetic-separate-threshold"),
    ))
    result = session.observe(screen, anchor, VisualKind.TEXT)
    assert result.candidate is None
    assert result.attempts[-1].threshold == 0.98
    assert calls == [(matcher.MATCH_MODE_RAW, 0.95, 1.0),
                     (matcher.MATCH_MODE_SMOOTH, 0.98, 1.0)]
    session = VisionSession(profile, kinds, representation_rules=(
        RepresentationRule(VisualKind.TEXT, 0.96, "synthetic-positive"),
    ))
    result = session.observe(screen, anchor, VisualKind.TEXT)
    assert result.candidate is not None
    assert result.strategy == matcher.MATCH_MODE_SMOOTH


def test_representation_rule_requires_provenance_and_never_switches_white_mask(monkeypatch):
    from dataclasses import replace

    with pytest.raises(ValueError, match="evidence"):
        RepresentationRule(VisualKind.TEXT, 0.96, "")
    with pytest.raises(ValueError, match="raw text"):
        RepresentationRule(VisualKind.WHITE_GLYPH, 0.96, "test")
    rule = RepresentationRule(VisualKind.TEXT, 0.96, "test")
    with pytest.raises(ValueError, match="unapproved"):
        VisionSession(representation_rules=(rule,))
    screen, anchors = _scene()
    profile = ViewportProfile(
        (220, 160), 1.0, (1.0,), 2, (220, 160), common_scales=(1.0,),
    )
    session = VisionSession(
        profile, frozenset({VisualKind.TEXT}), representation_rules=(rule,),
    )
    monkeypatch.setattr(matcher, "scan_unique_template", lambda *a, **kw:
                        matcher.CandidateScan(matcher.Match((30, 30), 0.80)))
    result = session.observe(
        screen, replace(anchors[0], mode=matcher.MATCH_MODE_WHITE_MASK), VisualKind.TEXT,
    )
    assert result.candidate is None
    assert {a.mode for a in result.attempts} == {matcher.MATCH_MODE_WHITE_MASK}


def test_invalid_response_is_unknown_not_a_proven_absence(monkeypatch):
    from auto_game_unified.core.visual_evidence import EvidenceTruth

    screen, anchors = _scene()
    monkeypatch.setattr(cv2, "matchTemplate", lambda *a, **kw:
                        np.array([[float("nan"), 0.1]], dtype=np.float32))
    session = VisionSession()
    assert session.observe(screen, anchors[0]).rejection == "invalid_response"
    assert session.observe_presence(screen, anchors[0]).truth is EvidenceTruth.UNKNOWN

def test_strict_repeated_scan_preserves_legacy_order_and_fails_closed(monkeypatch):
    rng = np.random.default_rng(55)
    template = rng.integers(0, 256, (12, 14, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (100, 150, 3), dtype=np.uint8)
    screen[10:22, 10:24] = template
    screen[65:77, 100:114] = template
    legacy = matcher.find_all_templates(screen, template, 0.95, min_gap=20)
    scan = matcher.scan_repeated_templates(screen, template, 0.95, min_gap=20)
    assert scan.rejection is None and scan.matches == tuple(legacy)
    capped = matcher.scan_repeated_templates(screen, template, 0.95, min_gap=20, max_matches=1)
    assert capped.rejection == "candidate_budget" and not capped.matches
    bad = matcher.scan_repeated_templates(screen, np.full_like(template, 255), 0.95)
    assert bad.rejection == "uninformative_template" and not bad.matches
    monkeypatch.setattr(cv2, "matchTemplate", lambda *a, **kw:
                        np.array([[float("nan"), 0.1]], dtype=np.float32))
    invalid = matcher.scan_repeated_templates(screen, template, 0.95)
    assert invalid.rejection == "invalid_response" and not invalid.matches

def test_repeated_scan_trace_distinguishes_returned_matches_and_rejection():
    from auto_game_unified.core.recognition_trace import (
        recognition_scope, recognition_snapshot, register_template_source,
    )

    rng = np.random.default_rng(55)
    template = rng.integers(0, 256, (12, 14, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (100, 150, 3), dtype=np.uint8)
    screen[10:22, 10:24] = template
    screen[65:77, 100:114] = template
    register_template_source(template, "test/repeated.png")
    with recognition_scope():
        scan = matcher.scan_repeated_templates(screen, template, 0.95, min_gap=20)
        capped = matcher.scan_repeated_templates(
            screen, template, 0.95, min_gap=20, max_matches=1,
        )
        rows = recognition_snapshot()
    assert len(rows) == 2
    assert rows[0]["result"] == "hit"
    assert rows[0]["details"]["template"] == "test/repeated.png"
    assert rows[0]["details"]["matches"] == [
        {"center": match.center, "score": match.score} for match in scan.matches
    ]
    assert rows[1]["result"] == "rejected"
    assert rows[1]["details"]["rejection"] == capped.rejection == "candidate_budget"
    assert rows[1]["score"] is None


def test_declared_category_dispatch_does_not_enable_state_or_repeated_candidates():
    from dataclasses import replace
    from auto_game_unified.core.visual_evidence import AtomEvidence

    screen, anchors = _scene(0.97)
    a = anchors[0]
    profile = calibrate(screen, anchors)
    assert profile is not None
    session = VisionSession(profile, frozenset({VisualKind.ICON, VisualKind.STATE, VisualKind.NUMERIC}))
    atom = AtomEvidence(
        "unknown_name", "fake.png", a.region, a.threshold,
        reference_size=a.reference_size, visual_kind=VisualKind.ICON,
    )
    assert session.observe_declared(screen, atom, a.template).candidate is not None
    for kind in (VisualKind.STATE, VisualKind.NUMERIC, VisualKind.NATIVE):
        assert session.observe_declared(
            screen, replace(atom, visual_kind=kind), a.template,
        ).candidate is None
    assert session.observe_declared(
        screen, replace(atom, cardinality="repeated"), a.template,
    ).rejection == "repeated_target"
    assert session.observe_declared(
        screen, replace(atom, alt_template_paths=("other.png",)), a.template,
    ).rejection == "variant_group_required"

def test_native_group_preserves_primary_when_variants_agree_and_rejects_conflicts():
    from auto_game_unified.core.vision_session import read_profile_group
    from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth

    rng = np.random.default_rng(2026)
    a = rng.integers(0, 256, (18, 22, 3), dtype=np.uint8)
    b = rng.integers(0, 256, (18, 22, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (100, 160, 3), dtype=np.uint8)
    screen[10:28, 20:42] = a
    atom = AtomEvidence("variant", "a.png", (0, 0, 160, 100), 0.95,
                        reference_size=(160, 100), alt_template_paths=("b.png",))
    same = read_profile_group(screen, atom, (a, a.copy()))
    assert same.truth is EvidenceTruth.PRESENT and same.selected_index == 0
    assert same.candidate.center == (31, 19)
    primary = read_profile_group(screen, atom, (a, b))
    assert primary.truth is EvidenceTruth.PRESENT and primary.selected_index == 0
    secondary = read_profile_group(screen, atom, (b, a))
    assert secondary.truth is EvidenceTruth.PRESENT and secondary.selected_index == 1
    assert read_profile_group(screen, atom, (a, None)).truth is EvidenceTruth.UNKNOWN
    assert read_profile_group(screen, atom, (a,)).rejection == "variant_count"
    assert read_profile_group(screen, atom, (a, np.full_like(a, 255))).truth is EvidenceTruth.UNKNOWN
    screen[60:78, 110:132] = b
    conflict = read_profile_group(screen, atom, (a, b))
    assert conflict.rejection == "variant_conflict" and conflict.candidate is None

def test_strict_scans_reject_invalid_input_and_preserve_intentional_overhang():
    rng = np.random.default_rng(31)
    template = rng.integers(0, 256, (12, 14, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (60, 80, 3), dtype=np.uint8)
    screen[43:55, 62:76] = template
    for image, ref, reason in (
        (np.empty((0, 0, 3), dtype=np.uint8), (80, 60), "invalid_image"),
        (np.zeros((60,), dtype=np.uint8), (80, 60), "invalid_image"),
        (screen.astype(np.float64), (80, 60), "invalid_image"),
        (screen[:, :, 0], (80, 60), "invalid_image"),
        (screen, (80, 80), "viewport_mismatch"),
    ):
        assert matcher.scan_unique_template(image, template, 0.95, reference_size=ref).rejection == reason
        assert matcher.scan_repeated_templates(image, template, 0.95, reference_size=ref).rejection == reason
    kwargs = {"region": (50, 35, 40, 35), "reference_size": (80, 60)}
    native = matcher.scan_unique_template(screen, template, 0.95, **kwargs)
    repeated = matcher.scan_repeated_templates(screen, template, 0.95, **kwargs)
    assert native.rejection is None and native.best.center == (69, 49)
    assert repeated.rejection is None and repeated.matches[0].center == native.best.center


def test_incomplete_fallback_measurement_cannot_authorize_another_candidate(monkeypatch):
    screen, anchors = _scene()
    profile = ViewportProfile((220, 160), 1.0, (0.99, 1.0, 1.01), 2)
    session = VisionSession(profile, frozenset({VisualKind.ICON}))

    def scan(*args, mode, template_scale, **kwargs):
        if template_scale == 1.01:
            return matcher.CandidateScan(None, rejection="invalid_response")
        return matcher.CandidateScan(matcher.Match((30, 30),
            0.8 if template_scale == 1.0 else 0.98, template_scale))

    monkeypatch.setattr(matcher, "scan_unique_template", scan)
    result = session.observe(screen, anchors[0], VisualKind.ICON)
    assert result.rejection == "incomplete_measurement"
    assert result.candidate is None


# ---- 文字锚点须显式声明共享兜底或有理由的排除 -------------------
# 原样近失标定：主线进行任务 0.757（阈0.80）、骑士团获得奖励 0.78。
# 检查全部文字锚点均有明确声明，且排除名单与代码完全一致。
_TEXT_FALLBACK_EXCEPTIONS = {
    # 理由见各路线 evidence 模块里对应的注释，改动前必须先改这里。
    "expedition": frozenset({"difficulty_confirm"}),
    "knights_donation": frozenset({"reward_title"}),
    "labyrinth_stone": frozenset({"select_team_button", "battle_start_button"}),
    "achievement": frozenset({"page_title", "popup_close_effect"}),
    # 队伍准备页与关卡入口页是同一颗金色按钮、只有文字不同（「进行任务」/「准备战斗」），
    # 整片低通会让两者互相串页（实测 stage.png 的首个动作会变错），改走限区精确文字佐证。
    "story": frozenset({"start_mission", "start_mission_updated"}),
    # 纯文字锚点改为限区 OCR 唯一读字，不再走模板近失补测。
    "penguin_purchase": frozenset({
        "forest_title", "altar_button", "altar_title", "nest_tab_label",
    }),
}


def _text_atoms_of_each_route():
    import importlib
    import pkgutil
    from pathlib import Path

    from auto_game_unified.games.epic7.evidence import __path__ as evidence_path

    templates = Path(__file__).resolve().parents[1] / "games" / "epic7" / "templates"
    found = {}
    for info in pkgutil.iter_modules(evidence_path):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(
            f"auto_game_unified.games.epic7.evidence.{info.name}"
        )
        for name, func in vars(module).items():
            if not (name.startswith("build_") and callable(func) and name.endswith("evidence")):
                continue
            try:
                profile = func(templates / info.name)
            except Exception:  # noqa: BLE001 - 缺素材的路线不参与这条守则
                continue
            found[info.name] = {
                key: atom for key, atom in profile.atoms.items()
                if atom.visual_kind is VisualKind.TEXT
            }
    return found


def test_every_text_anchor_declares_the_shared_fallback():
    missing = {}
    for route, atoms in _text_atoms_of_each_route().items():
        allowed = _TEXT_FALLBACK_EXCEPTIONS.get(route, frozenset())
        unregistered = {
            key for key, atom in atoms.items()
            if not atom.text_fallback and key not in allowed
        }
        if unregistered:
            missing[route] = sorted(unregistered)
    assert missing == {}, f"这些文字锚点没有登记共享兜底，也没有写例外理由：{missing}"


def test_text_fallback_exceptions_are_still_real():
    stale = {}
    for route, keys in _TEXT_FALLBACK_EXCEPTIONS.items():
        atoms = _text_atoms_of_each_route().get(route, {})
        for key in keys:
            atom = atoms.get(key)
            if atom is None or atom.text_fallback:
                stale.setdefault(route, []).append(key)
    assert stale == {}, f"例外名单与代码现状不符（已登记或已不存在）：{stale}"


def test_native_group_trace_identifies_actual_variant_measurements():
    from auto_game_unified.core.recognition_trace import recognition_scope, note_frame
    from auto_game_unified.core.vision_session import read_profile_group
    from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth

    rng = np.random.default_rng(419)
    a = rng.integers(0, 256, (18, 22, 3), dtype=np.uint8)
    b = rng.integers(0, 256, (18, 22, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (100, 160, 3), dtype=np.uint8)
    screen[10:28, 20:42] = b
    atom = AtomEvidence("variant", "a.png", (0, 0, 160, 100), 0.95,
                        reference_size=(160, 100), alt_template_paths=("b.png",))
    with recognition_scope() as trace:
        note_frame(screen)
        result = read_profile_group(screen, atom, (a, b))
    assert result.truth is EvidenceTruth.PRESENT
    assert result.selected_index == 1
    actual = [event for event in trace.events
              if event["name"] == "variant" and "template" in event.get("details", {})]
    assert [event["details"]["template"] for event in actual] == ["a.png", "b.png"]
    assert actual[0]["score"] < atom.threshold
    assert actual[1]["score"] >= atom.threshold
    assert actual[1]["frame"] == 1
    assert actual[1]["center"] == (31, 19)


def test_competing_scan_trace_preserves_candidate_scores_and_rejection(monkeypatch):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot

    rng = np.random.default_rng(42)
    a = rng.integers(0, 256, (8, 8, 3), dtype=np.uint8)
    b = rng.integers(0, 256, (8, 8, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (40, 40, 3), dtype=np.uint8)
    screen[10:18, 10:18] = a
    with recognition_scope():
        peaks = matcher.scan_competing_templates(screen, (a, b), 0.95, suppression_radius=(8, 8))
        with pytest.raises(matcher.InvalidVisualMeasurement):
            matcher.scan_competing_templates(screen, (a, b[:0]), 0.95, suppression_radius=(8, 8))
        events = recognition_snapshot()
    assert events[0]["details"]["count"] == len(peaks)
    assert events[0]["details"]["candidates"] == [
        {"origin": origin, "scores": scores} for origin, scores in peaks[:32]
    ]
    assert events[1]["result"] == "rejected"
    assert events[1]["details"]["rejection"] == "invalid_search_area"
    assert events[1]["score"] is None


@pytest.mark.parametrize(("shape", "region", "uses_content"), [
    ((1132, 1982, 3), (100, 80, 50, 30), True),
    ((1132, 1982, 3), (100, 40, 50, 30), False),
    ((1132, 1982, 3), (1900, 80, 50, 30), False),
    ((1010, 1700, 3), (100, 80, 50, 30), False),
])
def test_interior_profile_matching_preserves_diagnostic_and_action_points(
    monkeypatch, shape, region, uses_content,
):
    from auto_game_unified.core.vision_session import Attempt, NativeAtomReading
    from auto_game_unified.core.visual_evidence import EvidenceTruth

    def read(_session, frame, anchor, **_):
        x, y, *_ = anchor.region
        match = matcher.Match((x + 5, y + 9), 0.98)
        other = matcher.Match((x + 23, y + 16), 0.41)
        assert frame.shape == ((1080, 1920, 3) if uses_content else shape)
        assert anchor.reference_size == ((1920, 1080) if uses_content else (1982, 1132))
        return NativeAtomReading(EvidenceTruth.PRESENT, Attempt("raw", 1.0, match, other), match)

    monkeypatch.setattr(VisionSession, "read_native_atom", read)
    atom = AtomEvidence("button", "button.png", region, 0.95, prefer_content_view=True)
    frame = np.zeros(shape, np.uint8)
    frame[:52] = (22, 39, 81)
    frame[:, 1920:] = (66, 42, 79)
    result = read_profile_atom(frame, atom, np.empty((5, 5, 3), np.uint8))
    assert result.candidate == result.attempt.match == matcher.Match((region[0] + 5, region[1] + 9), 0.98)
    assert result.attempt.alternative == matcher.Match((region[0] + 23, region[1] + 16), 0.41)


@pytest.mark.parametrize("region", [(100, 40, 50, 30), (1900, 80, 50, 30)])
def test_cross_padding_template_uses_exact_local_window_and_restores_both_axes(monkeypatch, region):
    from auto_game_unified.core.vision_session import Attempt, NativeAtomReading
    from auto_game_unified.core.visual_evidence import EvidenceTruth

    x, y, w, h = region
    frame = np.zeros((1132, 1982, 3), dtype=np.uint8)
    frame[52:, :1920] = (17, 113, 213)
    expected = frame[y:y + h, x:x + w]

    def read(_session, pixels, anchor, **_):
        assert anchor.region == (0, 0, w, h)
        assert anchor.reference_size == (w, h)
        np.testing.assert_array_equal(pixels, expected)
        match = matcher.Match((5, 22), 0.98)
        other = matcher.Match((19, 24), 0.41)
        return NativeAtomReading(EvidenceTruth.PRESENT, Attempt("raw", 1.0, match, other), match)

    monkeypatch.setattr(VisionSession, "read_native_atom", read)
    atom = AtomEvidence("title", "title.png", region, 0.95, prefer_content_view=True)
    result = read_profile_atom(frame, atom, np.empty((5, 5, 3), np.uint8))
    assert result.candidate == result.attempt.match == matcher.Match((x + 5, y + 22), 0.98)
    assert result.attempt.alternative == matcher.Match((x + 19, y + 24), 0.41)
