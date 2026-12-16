"""The inspection tool must not start a route or send game input."""

from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tools import frame_geometry_check as check


@pytest.fixture
def canvas():
    frame = np.zeros((1132, 1982, 3), dtype=np.uint8)
    frame[52:, :1920] = (170, 33, 4)
    frame[52, 0] = (2, 5, 7)
    return frame


def test_both_views_share_one_observation_and_keep_rgb(canvas):
    report = check.inspect_canvas(canvas, source="fixture")
    assert report["observations"] == 1
    assert report["source"] == "fixture"
    assert report["coordinate_domains"] == {"legacy": [1982, 1132], "content": [1920, 1080]}
    assert report["padding_is_zero"] and report["exact_round_trip"]
    assert report["anchor_points"] == {
        "content_origin": [0, 0], "content_bottom_right": [1919, 1079],
        "top_padding": None, "right_padding": None,
    }
    assert report["mode"] == "read_only"


@pytest.mark.parametrize("shape", [(1080, 1920, 3), (1920, 1080, 3), (1132, 1982, 4)])
def test_unknown_or_wrong_coordinate_domain_is_rejected(shape):
    with pytest.raises(ValueError, match="1982×1132"):
        check.inspect_canvas(np.zeros(shape, dtype=np.uint8), source="fixture")


def test_nonzero_historical_padding_cannot_pass_equivalence(canvas):
    canvas[12, 23] = (1, 1, 1)
    report = check.inspect_canvas(canvas, source="fixture")
    assert not report["padding_is_zero"]
    assert not report["exact_round_trip"]


def test_lobby_ocr_disagreement_retains_evidence_without_issuing_an_action(canvas, monkeypatch):
    calls = []

    def read(image, region, literal, reference_size):
        calls.append((image.shape, region, literal, reference_size))
        if image.shape[:2] == (1132, 1982):
            return SimpleNamespace(center=(1818, 538), score=0.66058)
        return None

    monkeypatch.setattr(check, "_read_text", read)
    report = check.inspect_canvas(canvas, source="fixture", lobby_battle_text=True)
    assert calls == [
        ((1132, 1982, 3), (1650, 430, 332, 220), "战斗", (1982, 1132)),
        ((1080, 1920, 3), (1650, 378, 270, 220), "战斗", (1920, 1080)),
    ]
    evidence = report["lobby_battle_text"]
    assert evidence["legacy"] == {"point_in_content": [1818, 486], "score": 0.66058}
    assert evidence["clipped"] is None
    assert evidence["status"] == "different"
    assert report["observations"] == 1


def test_live_cli_reads_once_and_cannot_accept_live_route_flags(canvas, monkeypatch, capsys):
    calls = []

    def capture(backend):
        calls.append(backend)
        return canvas

    monkeypatch.setattr(check, "_capture_once", capture)
    assert check.main(["--backend", "pc"]) == 0
    assert calls == ["pc"]
    assert '"source": "pc"' in capsys.readouterr().out
    with pytest.raises(SystemExit, match="2"):
        check.main(["--backend", "pc", "--live", "--mode", "arena"])
    assert calls == ["pc"]


def test_read_failure_reports_only_exception_type_not_local_details(monkeypatch, capsys):
    def failed(_):
        raise RuntimeError("personal name and path must not go in the report")

    monkeypatch.setattr(check, "_capture_once", failed)
    assert check.main(["--backend", "emulator"]) == 1
    stdout = capsys.readouterr().out
    assert '"error": "RuntimeError"' in stdout and "personal name" not in stdout


def test_fixture_cli_uses_unicode_paths_and_does_not_call_capture(canvas, monkeypatch, tmp_path, capsys):
    from auto_game_unified.core.image_io import imwrite

    fixture = tmp_path / "本地大厅.png"
    assert imwrite(fixture, canvas[:, :, ::-1])

    def must_not_capture(_):
        pytest.fail("fixture inspection must not capture from a device")

    monkeypatch.setattr(check, "_capture_once", must_not_capture)
    assert check.main(["--fixture", str(fixture)]) == 0
    out = capsys.readouterr().out
    assert '"source": "fixture"' in out and '"exact_round_trip": true' in out
    assert str(fixture) not in out


@pytest.mark.parametrize(
    ("backend", "window_name"),
    [("pc", "Epic7PcWindow"), ("emulator", "Epic7Window")],
)
def test_capture_facade_uses_only_backend_capture(backend, window_name, canvas, monkeypatch):
    from auto_game_unified.core import pc_window, window

    calls = []

    class ParkedGame:
        def capture(self):
            calls.append("capture")
            return canvas

    for module, cls in ((pc_window, "Epic7PcWindow"), (window, "Epic7Window")):
        def factory(factory_name=cls):
            assert factory_name == window_name
            calls.append(factory_name)
            return ParkedGame()

        monkeypatch.setattr(module, cls, factory)
    assert check._capture_once(backend) is canvas
    assert calls == [window_name, "capture"]


def test_ocr_consumers_get_read_only_views_and_cannot_change_original(canvas, monkeypatch):
    before = canvas.copy()

    def read(image, *_):
        with pytest.raises(ValueError, match="read-only"):
            image[0, 0] = [255, 255, 255]
        return None

    monkeypatch.setattr(check, "_read_text", read)
    check.inspect_canvas(canvas, source="fixture", lobby_battle_text=True)
    assert canvas.flags.writeable
    np.testing.assert_array_equal(canvas, before)


def test_real_lobby_anchor_needs_compatible_roi_not_simple_crop():
    from pathlib import Path

    import cv2

    from auto_game_unified.core.image_io import imread

    frame = imread(
        Path(__file__).parent / "fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png"
    )
    assert frame is not None
    legacy = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    found = check.inspect_canvas(legacy, source="fixture", lobby_battle_candidate=True)
    evidence = found["lobby_battle_candidate"]
    assert evidence["compatibility_status"] == "same_candidate"
    assert evidence["legacy"]["point_in_content"] == [1818, 486]
    assert evidence["legacy"] == evidence["compatible_roi"]
    assert evidence["clipped"] is None


def test_real_lobby_anchor_masks_out_non_reconstructible_history():
    from pathlib import Path

    import cv2

    from auto_game_unified.core.image_io import imread

    frame = imread(
        Path(__file__).parent / "fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png"
    )
    assert frame is not None
    legacy = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    # A changed pixel outside the only probe ROI is not a replacement for
    # the distinct failure case where the ROI itself cannot be regenerated.
    legacy[0, 0] = 1
    outside = check.inspect_canvas(legacy, source="fixture", lobby_battle_candidate=True)
    assert not outside["exact_round_trip"]
    assert outside["lobby_battle_candidate"]["compatible_roi_exact_pixels"]
    legacy[500, 1940] = 1
    inside = check.inspect_canvas(legacy, source="fixture", lobby_battle_candidate=True)
    evidence = inside["lobby_battle_candidate"]
    assert evidence["compatible_roi"] is None
    assert not evidence["compatible_roi_exact_pixels"]
    assert evidence["compatibility_status"] == "incompatible_historical_padding"


@pytest.mark.parametrize("name", ["lobby_spectator_live_20261122", "quick_menu_over_lobby", "arena_mode"])
def test_lobby_battle_probe_does_not_invent_positive_in_other_scenes(name):
    from pathlib import Path

    import cv2

    from auto_game_unified.core.image_io import imread

    frame = imread(Path(__file__).parent / "fixtures/epic7_navigation" / f"{name}.png")
    assert frame is not None
    result = check.inspect_canvas(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), source="fixture",
                                  lobby_battle_candidate=True)
    evidence = result["lobby_battle_candidate"]
    assert evidence["legacy"] is None
    assert evidence["clipped"] is None
    assert evidence["compatible_roi"] is None
