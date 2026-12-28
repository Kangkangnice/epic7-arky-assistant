"""Frozen real-screen popup decisions, permissions and native click points."""
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.global_popups import build_global_popup_guard
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


@pytest.mark.parametrize("backend", ("pc", "emulator"))
def test_actual_native_popup_decisions_and_permission_contract(backend, monkeypatch):
    cases = json.loads((FIXTURES / "epic7_global" / "original_expectations.json").read_text(encoding="utf-8"))
    cases = {k.split("/", 1)[1]: v for k, v in cases.items() if k.startswith(backend + "/")}
    assert len(cases) == 40
    with matching_backend(backend):
        guard = build_global_popup_guard(
            resolve_template_dir(TEMPLATES, backend), reward_notice_guard=True,
            weekly_reward="diamond", allow_battle_start_confirm=True,
        )
        for name, expected in cases.items():
            pixels = np.asarray(Image.open(FIXTURES / name).convert("RGB"))
            frame_geometry.require_render_frame(pixels)
            assert asdict(guard.inspect_original(pixels)) == expected["inspect"], name
            # The read-only navigation veto invokes the same full, permitted
            # recognizer. Observe that real call rather than repeating the
            # equivalent image computation solely to inspect its output.
            observed = []
            real_find = guard._find_popup

            def observe_native_popup(screen, *, allow_battle_start=True, light=False):
                result = real_find(screen, allow_battle_start=allow_battle_start, light=light)
                observed.append((screen, allow_battle_start, light, result))
                return result

            with monkeypatch.context() as patch:
                patch.setattr(guard, "_find_popup", observe_native_popup)
                assert guard.navigation_is_blocked(pixels) == expected["blocked"], name
            assert len(observed) == 1, name
            screen, allowed, light, actual_full = observed[0]
            assert screen is pixels and allowed is True and light is False, name
            # The production full and light guards and their permission windows
            # retain separate outcomes even for the same actual screenshot.
            for allow in (True, False):
                for light in (True, False):
                    key = f"{allow}/{light}"
                    wanted = expected["scan"][key]
                    if allow and not light:
                        match, *meta = actual_full
                    else:
                        match, *meta = guard._find_popup(pixels, allow_battle_start=allow, light=light)
                    assert meta == wanted["meta"], (name, key)
                    assert (match is None) == (wanted["match"] is None), (name, key)
                    if match is not None:
                        assert list(match.center) == wanted["match"]["center"], (name, key)
                        assert frame_geometry.is_content_point(match.center)
                        assert match.score == pytest.approx(wanted["match"]["score"], abs=1e-5), (name, key)
                        assert match.scale == pytest.approx(wanted["match"]["scale"], abs=1e-6)


def test_popup_original_geometry_and_portrait_channel_fail_closed():
    guard = build_global_popup_guard(TEMPLATES, reward_notice_guard=True, weekly_reward="diamond", allow_battle_start_confirm=True)
    pixels = np.asarray(Image.open(FIXTURES / "epic7_global" / "network_reconnect.png").convert("RGB"))
    assert pixels.shape == (1080, 1920, 3)
    for invalid in (pixels[:-1], pixels[:, :-1], np.zeros((1081, 1920, 3), dtype=np.uint8)):
        assert guard.navigation_is_blocked(invalid)
        assert guard.inspect_original(invalid).reason == "invalid-original-frame"
        with pytest.raises(ValueError):
            guard._find_popup(invalid)
    portrait = np.zeros((1920, 1080, 3), dtype=np.uint8)
    actual, handled = guard(None, portrait)
    assert actual is portrait and not handled
