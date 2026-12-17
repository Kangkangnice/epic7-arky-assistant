import json
from pathlib import Path
from time import perf_counter

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.content_target import observe_content_pair
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tools.frame_geometry_pair import main


FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("obstruction", [False, True])
def test_cli_reads_only_one_same_target_pair_from_the_selected_backend(backend, obstruction, monkeypatch, capsys):
    from auto_game_unified.core import pc_window, window

    def original(group, name):
        return frame_geometry.render_view(read_rgb_fixture(FIXTURES / group / name, crop_to_reference=False))

    lobby = original("epic7_navigation", "lobby_bright_illustration_live_20261215.png")
    second = original("epic7_global", "web_network_error_live_20261007.png") if obstruction else lobby
    frames = iter((lobby, second))
    calls = []

    class OnlyRead:
        def capture_matching_content_pair(self):
            calls.append(backend)
            return observe_content_pair(lambda: (next(frames), "offline target", perf_counter()))

        def __getattr__(self, name):
            pytest.fail(f"CLI must not access device operation {name}")

    owner, name = (pc_window, "Epic7PcWindow") if backend == "pc" else (window, "Epic7Window")
    monkeypatch.setattr(owner, name, OnlyRead)
    assert main(["--backend", backend]) == (2 if obstruction else 0)
    report = json.loads(capsys.readouterr().out)
    assert calls == [backend]
    assert report["mode"] == "read_only" and report["dispatch"] == "forbidden"
    assert report["capture_pair"] == "same_target"
    assert not report["retirement_ready"]
    if obstruction:
        assert report["foreground"][1]["name"] == "web_network_error"
        assert "comparison_point" not in report
    else:
        assert report["comparison_point"] == [1818, 486]
        assert not report["foreground_fully_verified"]


def test_cli_does_not_claim_same_target_if_the_backend_rejects_the_pair(monkeypatch, capsys):
    from auto_game_unified.core import window

    class ChangedTarget:
        def capture_matching_content_pair(self):
            raise SceneEvidenceUnconfirmed("different mocked device")

    monkeypatch.setattr(window, "Epic7Window", ChangedTarget)
    assert main(["--backend", "emulator"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report == {"mode": "read_only", "dispatch": "forbidden", "backend": "emulator",
                      "error": "SceneEvidenceUnconfirmed"}
