from unittest.mock import Mock

import numpy as np

from auto_game_unified.games.epic7.unknown_screen import UnknownPopupRecovery


def test_unknown_popup_recovery_waits_and_saves_before_click():
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    time = [0.0]
    events = []
    find = Mock(return_value=(950, 900))
    recovery = UnknownPopupRecovery(
        now=lambda: time[0],
        find_close=find,
        retain=lambda context, image: events.append(("save", context, image is frame)) or True,
        click=lambda point, action: events.append(("click", point, action)),
    )
    for now in (0, 1, 9.9):
        time[0] = now
        assert not recovery.handle(frame, context="story", eligible=True)
    find.assert_not_called()
    time[0] = 10
    assert not recovery.handle(frame, context="story", eligible=True)
    time[0] = 11
    assert recovery.handle(frame, context="story", eligible=True)
    assert events == [
        ("save", "story", True),
        ("click", (950, 900), "dismiss-unknown-popup"),
    ]
    time[0] = 15
    assert not recovery.handle(frame, context="story", eligible=True)
    time[0] = 16
    assert not recovery.handle(frame, context="story", eligible=True)
    time[0] = 17
    assert recovery.handle(frame, context="story", eligible=True)
    time[0] = 30
    assert not recovery.handle(frame, context="story", eligible=True)
    assert len(events) == 4


def test_known_or_ineligible_frame_resets_timer_and_failed_save_never_clicks():
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    time = [0]
    click = Mock()
    save = Mock(return_value=False)
    recovery = UnknownPopupRecovery(now=lambda: time[0], find_close=lambda _: (1, 2),
                                    retain=save, click=click)
    recovery.handle(frame, context="story", eligible=True)
    time[0] = 9
    recovery.handle(frame, context="story", eligible=False)
    time[0] = 10
    recovery.handle(frame, context="story", eligible=True)
    time[0] = 19
    assert not recovery.handle(frame, context="story", eligible=True)
    save.assert_not_called()
    time[0] = 20
    assert not recovery.handle(frame, context="story", eligible=True)
    time[0] = 21
    assert not recovery.handle(frame, context="story", eligible=True)
    save.assert_called_once()
    click.assert_not_called()


def test_original_pixel_close_agrees_with_archived_reference_examples():
    from pathlib import Path

    from PIL import Image

    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.global_popups import (
        find_generic_click_close, find_generic_close_content,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template

    root = Path(__file__).resolve().parents[1]
    template_root = root / "games/epic7/templates"
    relative = "navigation/worldboss_support_reward_close.png"
    assert resolve_template(template_root, relative, "pc") == resolve_template(template_root, relative, "emulator")
    template = np.asarray(Image.open(template_root / relative).convert("RGB"))
    for filename in (
        "unregistered_click_close_with_arrow_live_20261122.png",
        "unregistered_click_close_with_arrow_second_live_20261122.png",
    ):
        legacy = np.asarray(Image.open(root / "tests/fixtures/epic7_global" / filename).convert("RGB"))
        for backend in ("pc", "emulator"):
            with matching_backend(backend):
                reference_match = find_generic_click_close(legacy, template)
                original_match = find_generic_close_content(frame_geometry.render_view(legacy), template)
                assert reference_match is not None and original_match is not None
                assert original_match.center == frame_geometry.to_render_point(reference_match.center)
                assert abs(original_match.score - reference_match.score) < 1e-5


def test_unknown_popup_evidence_survives_later_route_snapshot_and_failed_run(tmp_path, monkeypatch):
    import json
    from zipfile import ZipFile

    from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, read_unknown_popup_evidence
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.desktop.report import export_failure_report

    first = tmp_path / "session" / "first_failure.zip"
    first.parent.mkdir()
    monkeypatch.setenv(FAILURE_WINDOW_ENV, str(first))
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[300:500, 200:400, 0] = 255
    route1 = Runtime(lambda: frame, lambda _point: None, diagnostic_dir=tmp_path / "epic7_story",
                     raw_landscape_capture=True)
    route1.capture()
    assert route1.retain_unknown_popup("主线:等待结算", frame)
    route1.record_snapshot("completed")
    route2 = Runtime(lambda: frame, lambda _point: None, diagnostic_dir=tmp_path / "epic7_arena",
                     raw_landscape_capture=True)
    route2.capture()
    assert route2.retain_unknown_popup("竞技场:等待结果", frame)
    route2.record_snapshot("completed")
    latest = first.with_name("latest_run.zip")
    evidence = read_unknown_popup_evidence(latest)
    assert len(evidence) == 4
    for is_failure in (False, True):
        if is_failure:
            route2.record_failure(RuntimeError("test incident"))
        archive = export_failure_report(
            root=tmp_path, modes=("story", "arena"), backend="pc",
            pc_input_mode="background", exit_code=1 if is_failure else 0,
            last_output="", incident_path=first if is_failure else latest,
            latest_snapshot=not is_failure,
        )
        with ZipFile(archive) as result:
            meta_name = next(n for n in result.namelist() if n.endswith("/report.json"))
            metadata = json.loads(result.read(meta_name))
            assert len(metadata["unknown_popup_recoveries"]) == 2
            for key, expected in evidence.items():
                member = next(n for n in result.namelist() if n.endswith("/" + key))
                if key.endswith(".png"):
                    assert result.read(member) == expected


def test_unknown_popup_evidence_refuses_capacity_and_preserves_saved_frame(tmp_path, monkeypatch):
    from auto_game_unified.core import failure_history as history

    first = tmp_path / "first_failure.zip"
    frame = np.zeros((1080, 1920, 3), np.uint8)
    history.save_unknown_popup_evidence(first, "first", frame)
    prior = history.read_unknown_popup_evidence(first)
    monkeypatch.setattr(history, "UNKNOWN_POPUP_EVIDENCE_BYTES", 1)
    import pytest
    with pytest.raises(OSError, match="容量不足"):
        history.save_unknown_popup_evidence(first, "next", frame)
    assert history.read_unknown_popup_evidence(first) == prior


def test_runner_closes_only_after_ten_seconds_unknown_and_then_resumes(tmp_path, monkeypatch):
    from enum import Enum

    from PIL import Image
    from pathlib import Path

    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, read_unknown_popup_evidence
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.global_popups import find_generic_close_content
    from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
    from auto_game_unified.games.epic7.unknown_screen import UnknownPage

    root = Path(__file__).resolve().parents[1]
    legacy = np.asarray(Image.open(
        root / "tests/fixtures/epic7_global/unregistered_click_close_with_arrow_live_20261122.png"
    ).convert("RGB"))
    screen = frame_geometry.render_view(legacy)
    template = np.asarray(Image.open(
        root / "games/epic7/templates/navigation/worldboss_support_reward_close.png"
    ).convert("RGB"))
    first = tmp_path / "session" / "first_failure.zip"
    first.parent.mkdir()
    monkeypatch.setenv(FAILURE_WINDOW_ENV, str(first))
    time = [0.0]
    clicks = []

    class State(Enum):
        WAIT_RESULTS = "wait_results"

    class Machine:
        state = State.WAIT_RESULTS
        completed_cycles = 0
        _confirmed_page = ""

        def preview(self, frame):
            if not clicks:
                raise UnknownPage("unknown")
            return None, (self.state, self.completed_cycles + 1)

        def next_action(self, frame):
            assert clicks
            self.completed_cycles += 1
            self._confirmed_page = "真实业务结算"
            return None

    machine = Machine()

    def click(point):
        assert machine.completed_cycles == 0
        assert len(read_unknown_popup_evidence(first)) == 2
        clicks.append((time[0], point))

    runtime = Runtime(
        lambda: screen, click, raw_landscape_capture=True,
        landscape_input_is_content=True,
        diagnostic_dir=tmp_path / "epic7_story", monotonic=lambda: time[0],
    )
    runtime.set_unknown_popup_finder(lambda frame: find_generic_close_content(frame, template).center)
    runner = ModeRunnerBase(machine, runtime, sleep=lambda seconds: time.__setitem__(0, time[0] + seconds))
    runner._TIMEOUT_SECONDS = {State.WAIT_RESULTS: 45}
    runner._ALLOW_UNKNOWN_SCREEN_WAKE = False
    assert runner.run(max_cycles=1) == 1
    assert len(clicks) == 1 and 10 <= clicks[0][0] < 45
    assert machine.completed_cycles == 1


def test_known_incomplete_business_page_never_enters_generic_recovery(tmp_path, monkeypatch):
    from enum import Enum
    from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
    from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

    class State(Enum):
        REWARD = "reward"

    class Machine:
        state = State.REWARD
        completed_cycles = 0
        _confirmed_page = ""

        def preview(self, _):
            raise UnrecognizedScreen("recognized reward but close button not confirmed")

    screen = np.ones((1080, 1920, 3), dtype=np.uint8) * 80
    time = [0.0]
    click, finder = Mock(), Mock(return_value=(950, 900))
    first = tmp_path / "session" / "first_failure.zip"
    first.parent.mkdir()
    monkeypatch.setenv(FAILURE_WINDOW_ENV, str(first))
    runtime = Runtime(
        lambda: screen, click, raw_landscape_capture=True,
        landscape_input_is_content=True,
        diagnostic_dir=tmp_path / "epic7_story", monotonic=lambda: time[0],
    )
    runtime.set_unknown_popup_finder(finder)
    runner = ModeRunnerBase(Machine(), runtime, sleep=lambda seconds: time.__setitem__(0, time[0] + seconds))
    runner._ALLOW_UNKNOWN_SCREEN_WAKE = False
    runner._TIMEOUT_SECONDS = {State.REWARD: 15}
    import pytest
    with pytest.raises(RuntimeError, match="recognized reward"):
        runner.run(max_cycles=1)
    finder.assert_not_called()
    click.assert_not_called()
