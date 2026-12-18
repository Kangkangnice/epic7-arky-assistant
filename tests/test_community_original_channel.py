"""Exercise the original-only factory with the real community channel switch."""

from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import PORTRAIT_PIXELS, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.community import attach_dual_channel


@pytest.fixture
def channels(monkeypatch, tmp_path):
    landscape = np.zeros((1080, 1920, 3), dtype=np.uint8)
    portrait = np.zeros((1920, 1080, 3), dtype=np.uint8)
    landscape[-1, -1] = (15, 25, 35)
    portrait[-1, -1] = (51, 25, 11)
    phone = Mock()
    phone.is_portrait.return_value = False
    phone.capture.return_value = portrait
    window = Mock()
    window.capture_content.return_value = landscape
    monkeypatch.setattr(main, "Epic7Window", lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)

    def forbid_full_canvas(*_args):
        pytest.fail("original channel built the full old canvas")

    monkeypatch.setattr(frame_geometry, "embed_render_frame", forbid_full_canvas)
    runtime = main._build_runtime("community", False, raw_landscape_capture=True)
    switch = attach_dual_channel(runtime, phone)
    guard = Mock(side_effect=lambda _runtime, frame: (frame, False))
    runtime.set_capture_guard(guard)
    history = Mock()
    monkeypatch.setattr(runtime, "failure_history", history)
    return runtime, switch, phone, window, portrait, landscape, guard, history


def test_both_channels_publish_original_frames_and_use_matching_coordinates(channels):
    runtime, switch, phone, window, portrait, landscape, guard, history = channels
    assert runtime.capture() is landscape
    runtime.click((1700, 600), "enter-portrait")
    window.click_content.assert_called_once_with((1700, 548))
    assert history.record_operation.call_args.kwargs["point_coordinate_space"] == "legacy_canvas_px"
    phone.is_portrait.return_value = True
    switch.expect("portrait")
    assert runtime.capture() is portrait
    assert runtime.is_registered_portrait_frame(portrait)
    assert not runtime.is_registered_portrait_frame(portrait.copy())
    history.observe.assert_called_with(portrait, image_coordinate_space=PORTRAIT_PIXELS)
    runtime.click((1079, 1919), "raw-portrait")
    phone.click.assert_called_once_with((1079, 1919))
    assert history.record_operation.call_args.kwargs["point_coordinate_space"] == PORTRAIT_PIXELS
    runtime.swipe((100, 1700), (100, 400), 420, "raw-portrait-scroll")
    phone.swipe.assert_called_once_with((100, 1700), (100, 400), 420)
    assert history.record_operation.call_args.kwargs["point_coordinate_space"] == PORTRAIT_PIXELS
    assert guard.call_count == 1

    runtime.back("leave-portrait")
    phone.back.assert_called_once_with()
    phone.is_portrait.return_value = False
    switch.expect("landscape")
    assert runtime.capture() is landscape
    history.observe.assert_called_with(landscape, image_coordinate_space="game_content_px")
    assert not runtime.is_registered_portrait_frame(portrait)
    assert guard.call_count == 2
    runtime.click((100, 250), "again-landscape")
    window.click_content.assert_called_with((100, 198))
    assert phone.click.call_count == 1


def test_unmarked_portrait_is_not_accepted_from_landscape_callback(channels):
    runtime, _switch, phone, window, portrait, _landscape, guard, _history = channels
    window.capture_content.return_value = portrait
    with pytest.raises(SceneEvidenceUnconfirmed, match="原图取图通道"):
        runtime.capture()
    guard.assert_not_called()
    with pytest.raises(SceneEvidenceUnconfirmed, match="有效画面"):
        runtime.click((100, 100), "stale")
    phone.click.assert_not_called()
    window.click_content.assert_not_called()


def test_marked_wrong_format_and_untrusted_guard_result_fail_closed(channels):
    runtime, switch, phone, window, portrait, landscape, guard, _history = channels
    phone.is_portrait.return_value = True
    phone.capture.return_value = landscape
    switch.expect("portrait")
    with pytest.raises(SceneEvidenceUnconfirmed, match="竖屏通道"):
        runtime.capture()
    guard.assert_not_called()

    phone.is_portrait.return_value = False
    switch.expect("landscape")
    guard.side_effect = lambda _runtime, _frame: (portrait, True)
    with pytest.raises(SceneEvidenceUnconfirmed, match="原图取图通道"):
        runtime.capture()
    with pytest.raises(SceneEvidenceUnconfirmed, match="有效画面"):
        runtime.swipe((100, 300), (100, 250), 400, "wrong-guard")
    phone.swipe.assert_not_called()
    window.swipe_content.assert_not_called()


def test_orientation_change_invalidates_coordinates_until_a_new_valid_frame(channels):
    runtime, switch, phone, window, portrait, landscape, _guard, history = channels
    assert runtime.capture() is landscape
    phone.is_portrait.return_value = True
    with pytest.raises(SceneEvidenceUnconfirmed, match="方向已变化"):
        runtime.click((100, 100), "stale-landscape")
    history.record_operation.assert_not_called()
    switch.expect("portrait")
    assert runtime.capture() is portrait
    with pytest.raises(SceneEvidenceUnconfirmed, match="超出竖屏"):
        runtime.swipe((50, 1920), (50, 950), 500, "outside-portrait")
    phone.swipe.assert_not_called()

    phone.is_portrait.return_value = False
    with pytest.raises(SceneEvidenceUnconfirmed, match="方向已变化"):
        runtime.click((100, 100), "stale-portrait")
    with pytest.raises(SceneEvidenceUnconfirmed, match="有效画面"):
        runtime.click((100, 100), "replay-stale")
    history.record_operation.assert_not_called()
    phone.click.assert_not_called()
    window.click_content.assert_not_called()

def test_orientation_probe_error_cannot_send_or_log_input(channels, capsys):
    runtime, switch, phone, window, _portrait, landscape, _guard, history = channels
    assert runtime.capture() is landscape
    phone.is_portrait.side_effect = RuntimeError("test probe failure")
    with pytest.raises(SceneEvidenceUnconfirmed, match="无法确认设备方向"):
        runtime.click((100, 400), "uncertain-orientation")
    assert "发起点击 动作=uncertain-orientation" not in capsys.readouterr().out
    with pytest.raises(SceneEvidenceUnconfirmed, match="有效画面"):
        runtime.click((100, 400), "repeat-stale")
    assert switch.state == switch.LANDSCAPE
    history.record_operation.assert_not_called()
    phone.click.assert_not_called()
    window.click_content.assert_not_called()
