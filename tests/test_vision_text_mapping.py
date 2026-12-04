import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth
from auto_game_unified.games.epic7 import shared_text
from auto_game_unified.tools.vision_text_mapping import _matched_region, observe_text


def _scene(*, noisy=False, duplicate=False):
    template = np.full((36, 104, 3), (22, 37, 64), dtype=np.uint8)
    cv2.putText(template, "OK", (24, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (242, 248, 252), 2)
    screen = np.full((96, 272, 3), (32, 45, 62), dtype=np.uint8)
    patch = template
    if noisy:
        noise = np.random.default_rng(45).normal(0, 46, template.shape)
        patch = np.clip(template + noise, 0, 255).astype(np.uint8)
    screen[25:61, 16:120] = patch
    if duplicate:
        screen[25:61, 147:251] = patch
    atom = AtomEvidence("label", "unused.png", (8, 15, 248, 58), 0.92, reference_size=(272, 96))
    return screen, atom, template


def test_native_match_uses_frame_coordinates_and_skips_ocr(monkeypatch):
    screen, atom, template = _scene()
    monkeypatch.setattr(shared_text, "find_exact_text", lambda *_: pytest.fail("unexpected OCR"))
    with matcher.matching_backend("pc"):
        result = observe_text(screen, atom, template, "OK")
    assert result.truth is EvidenceTruth.PRESENT
    assert result.attempt.mode == matcher.MATCH_MODE_RAW
    assert result.candidate is not None
    assert result.candidate.center == (68, 43)


@pytest.mark.parametrize(
    ("read_center", "expected"),
    [((70, 43), EvidenceTruth.PRESENT), ((178, 43), EvidenceTruth.UNKNOWN), (None, EvidenceTruth.UNKNOWN)],
)
def test_pc_fallback_requires_the_literal_at_the_template_location(monkeypatch, read_center, expected):
    screen, atom, template = _scene(noisy=True)
    reads = []

    def exact_text(_screen, region, literal, reference_size):
        reads.append((region, literal, reference_size))
        return matcher.Match(read_center, 0.99) if read_center else None

    monkeypatch.setattr(shared_text, "find_exact_text", exact_text)
    with matcher.matching_backend("pc"):
        result = observe_text(screen, atom, template, "OK")
    assert result.truth is expected
    assert reads[0] == ((16, 25, 104, 36), "OK", atom.reference_size)
    assert result.attempt.mode == matcher.MATCH_MODE_SMOOTH
    assert result.attempt.threshold == atom.threshold
    if expected is EvidenceTruth.PRESENT:
        assert len(reads) == 1
        assert result.candidate is not None
        assert result.candidate.center == pytest.approx((68, 43), abs=2)
    else:
        assert reads[1:] == [(atom.region, "OK", atom.reference_size)]
        assert result.candidate is None
        assert result.attempt.rejection == "literal_not_confirmed"


def test_ocr_footprint_maps_from_a_resized_frame_to_reference_coordinates():
    screen, atom, template = _scene()
    half_size = screen[::2, ::2]
    match = matcher.Match((34, 22), 0.95)
    assert _matched_region(half_size, atom, template, match) == (16, 26, 104, 36)


def test_pc_multiple_visual_peaks_do_not_supply_a_point(monkeypatch):
    screen, atom, template = _scene(noisy=True, duplicate=True)
    monkeypatch.setattr(shared_text, "find_exact_text", lambda *_: pytest.fail("ambiguous geometry"))
    with matcher.matching_backend("pc"):
        result = observe_text(screen, atom, template, "OK")
    assert result.truth is EvidenceTruth.UNKNOWN
    assert result.candidate is None
    assert result.attempt.rejection == "multiple_peaks"


def test_emulator_keeps_existing_evidence(monkeypatch):
    screen, atom, template = _scene(noisy=True)
    monkeypatch.setattr(shared_text, "find_exact_text", lambda *_: pytest.fail("unexpected OCR"))
    with matcher.matching_backend("emulator"):
        result = observe_text(screen, atom, template, "OK")
        baseline = shared_text.read_text_backed_atom(screen, atom, template)
    assert result == baseline
    assert result.truth is EvidenceTruth.ABSENT


def test_expedition_text_is_read_in_the_matched_button_footprint():
    from auto_game_unified.games.epic7.evidence.expedition import build_expedition_evidence
    from auto_game_unified.tools.vision_baseline import ROOT

    evidence = build_expedition_evidence(ROOT / "games/epic7/templates/expedition")
    atom = evidence.atom("home")
    template = matcher.load_template(str(evidence.template_root / atom.template_path))
    screen = matcher.load_template(str(ROOT / "tests/fixtures/epic7_expedition/home_pc_live_20261204.png"))
    with matcher.matching_backend("pc"):
        result = observe_text(screen, atom, template, "我的通缉传单")
    assert result.truth is EvidenceTruth.PRESENT
    assert result.candidate is not None
    assert result.candidate.center == pytest.approx((1693, 1039), abs=4)


def test_a_readable_grey_request_label_does_not_authorize_the_request():
    from auto_game_unified.games.epic7.evidence.knights_donation import build_knights_donation_evidence
    from auto_game_unified.games.epic7.knights_donation import KnightsDonationStateMachine
    from auto_game_unified.tools.vision_baseline import ROOT

    evidence = build_knights_donation_evidence(ROOT / "games/epic7/templates/knights_donation")
    atom = evidence.atom("request_support_button")
    template = matcher.load_template(str(evidence.template_root / atom.template_path))
    frame = ROOT / "tests/fixtures/epic7_knights_donation_pc/resource_support_pc_live_20261102.png"
    screen = matcher.load_template(str(frame))
    with matcher.matching_backend("pc"):
        reading = observe_text(screen, atom, template, "请求支援")
        action = KnightsDonationStateMachine(evidence.template_root).next_action(screen)
    assert reading.truth is EvidenceTruth.PRESENT
    assert action.name == "support-one"
