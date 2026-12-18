"""Explicit #174 release gate: python -m pytest tests/default_raw_cutover_gate.py.

Run only against the cutover candidate. The compatibility runtime must fail
this gate, not skip it or report a successful cutover.
"""

from functools import wraps
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.community import attach_dual_channel
from auto_game_unified.tests.test_shared_pc_business_replay import (
    _frame,
    test_sanctuary_default_claim_receipts_and_closeout as _replay_sanctuary,
    test_world_boss_default_two_battles_receipt_and_closeout as _replay_world_boss,
)


def _forbid_full_canvas(monkeypatch, *, allow_portrait=False):
    def reject(_frame):
        pytest.fail("Default runtime rebuilt the full 1982×1132 compatibility canvas")

    monkeypatch.setattr(frame_geometry, "embed_render_frame", reject, raising=False)
    allowed = {(1080, 1920, 3)}
    if allow_portrait:
        allowed.add((1920, 1080, 3))

    def guarded_read(read):
        @wraps(read)
        def validate_shape(runtime):
            received = read(runtime)
            assert received.dtype == np.uint8
            assert received.shape in allowed, f"{read.__name__} published unsupported frame {received.shape}"
            return received

        return validate_shape

    # Check both backend captures and the frame actually returned after guards.
    for name in ("capture_unguarded", "capture"):
        monkeypatch.setattr(Runtime, name, guarded_read(getattr(Runtime, name)))


@pytest.fixture(params=["pc", "emulator"])
def backend(request):
    return request.param


def _runtime(monkeypatch, tmp_path, backend, raw):
    window = Mock()
    window.capture_content.return_value = raw
    window.capture.side_effect = AssertionError("device returned a legacy backend capture")
    factory = "Epic7PcWindow" if backend == "pc" else "Epic7Window"
    monkeypatch.setattr(main, factory, lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)
    return main._build_runtime("sanctuary", dry_run=False, window_backend=backend), window


def test_default_landscape_publishes_unchanged_game_pixels(monkeypatch, tmp_path, backend):
    raw = frame_geometry.render_view(_frame("epic7_sanctuary", "home")).copy()
    _forbid_full_canvas(monkeypatch)
    runtime, window = _runtime(monkeypatch, tmp_path, backend, raw)
    seen = []
    def remember(_runtime, frame):
        seen.append(frame)
        return frame, False

    runtime.set_capture_guard(remember)
    actual = runtime.capture()
    assert seen[0] is actual
    assert actual.shape == raw.shape
    np.testing.assert_array_equal(actual, raw)
    window.capture_content.assert_called_once_with()
    window.capture.assert_not_called()


@pytest.mark.parametrize("replay", [_replay_sanctuary, _replay_world_boss], ids=["sanctuary", "worldboss"])
def test_archived_route_completes_receipts_and_return_without_old_canvas(
    monkeypatch, tmp_path, backend, replay,
):
    _forbid_full_canvas(monkeypatch)
    # Replay follows the real factory and route entry point, and checks the
    # observed inputs, both claim receipts and the actual return-to-lobby.
    replay(monkeypatch, tmp_path, backend)


def test_community_portrait_untouched_and_return_uses_plain_landscape(monkeypatch, tmp_path):
    portrait_pixels = np.zeros((1920, 1080, 3), dtype=np.uint8)
    portrait_pixels[1900, 110] = (175, 8, 30)
    raw = frame_geometry.render_view(_frame("epic7_sanctuary", "lobby_entry")).copy()
    _forbid_full_canvas(monkeypatch, allow_portrait=True)
    runtime, window = _runtime(monkeypatch, tmp_path, "emulator", raw)
    portrait = Mock()
    portrait.capture.return_value = portrait_pixels
    portrait.is_portrait.return_value = True
    switch = attach_dual_channel(runtime, portrait)
    switch.expect("portrait")
    assert runtime.capture() is portrait_pixels
    runtime.click((110, 1900), "portrait-only")
    portrait.click.assert_called_once_with((110, 1900))
    window.capture_content.assert_not_called()
    window.click_content.assert_not_called()

    switch.expect("landscape")
    portrait.is_portrait.return_value = False
    landscape = runtime.capture()
    assert landscape.shape == raw.shape
    np.testing.assert_array_equal(landscape, raw)
    window.capture_content.assert_called_once_with()
    portrait.capture.assert_called_once_with()
