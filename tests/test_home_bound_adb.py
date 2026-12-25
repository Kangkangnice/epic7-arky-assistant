"""Replay real screen evidence through HomeReturn; the ADB runner never runs a command."""

from pathlib import Path
import subprocess

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.emulator_adb import GAME_PACKAGES, AdbDeviceSpec, AdbEmulatorClient
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.runtime import ManualStop, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.window import Epic7Window
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates


ROOT = Path(__file__).resolve().parents[1]
BOOT = b"12fafdd5-9be6-4332-a53b-829be93e2ec5"
FIXTURES = {
    "room": ("epic7_labyrinth_stone", "room.png"),
    "pause": ("epic7_labyrinth_stone", "pause_menu.png"),
    "confirm": ("epic7_labyrinth_stone", "giveup_confirm.png"),
    "detail": ("epic7_labyrinth_stone", "detail_after_giveup.png"),
    "quick_menu": ("epic7_labyrinth_stone", "quick_menu.png"),
    "lobby": ("epic7_navigation", "lobby.png"),
    "unknown": ("epic7_labyrinth_stone", "unknown_dialog.png"),
}


@pytest.fixture(scope="module")
def assets():
    screens, pngs = {}, {}
    for name, (directory, filename) in FIXTURES.items():
        legacy = imread(ROOT / "tests/fixtures" / directory / filename)
        assert legacy is not None
        content = frame_geometry.render_view(legacy)
        success, png = cv2.imencode(".png", content)
        assert success
        pngs[name] = png.tobytes()
        screens[name] = cv2.cvtColor(content, cv2.COLOR_BGR2RGB)
    # Controlled invalid-device-frame counterexample: unlike the route archives
    # above, this frame is intentionally simulated.
    invalid = np.zeros_like(screens["room"])
    success, png = cv2.imencode(".png", invalid)
    assert success
    pngs["invalid"] = png.tobytes()
    screens["invalid"] = invalid
    return screens, pngs


class _Replay:
    """Archive state machine and hardware substitute; no fixture represents a live run here."""

    def __init__(self, assets, *, return_result, use_old_frame=False, stop_after=None):
        self.screens, self.pngs = assets
        self.legacy_screens = {
            phase: legacy_frame_archive.embed_render_frame(content)
            for phase, content in self.screens.items()
        }
        self.return_result = return_result
        self.use_old_frame = use_old_frame
        self.stop_after = stop_after
        self.phase = "room"
        self.transient = []
        self.captures = []
        self.requests = []
        self.back_attempts = []
        self.clicks = []
        self.logs = []
        self.time = 0.0
        self.sent_keys = 0
        client = AdbEmulatorClient(
            Path("mock-adb.exe"),
            AdbDeviceSpec("emulator-5554", 4321, GAME_PACKAGES[0]),
            runner=self.adb,
        )
        self.window = Epic7Window(client=client)
        self.runtime = Runtime(
            self.capture,
            self.click,
            back=self.back,
            emit=self.logs.append,
            stop_requested=lambda: self.stop_after is not None and len(self.captures) >= self.stop_after,
            monotonic=lambda: self.time,
        )
        self.navigator = Epic7Navigator(
            build_navigation_templates(ROOT / "games/epic7/templates"),
            self.runtime,
            sleep=self.sleep,
            transition_frames=2,
        )
        actual_observe = self.navigator.observe
        observations = {}

        def observe_archive(screen):
            # Polling sees the exact same archive object until the mock progresses.
            # Cache only its real classifier result, never supply a test page label.
            key = id(screen)
            entry = observations.get(key)
            if entry is None or entry[0] is not screen:
                entry = (screen, actual_observe(screen))
                observations[key] = entry
            return entry[1]

        self.navigator.observe = observe_archive
        self.home = main.HomeReturn(self.navigator, self.runtime, mode="labyrinth_stone")

    def sleep(self, seconds):
        self.time += seconds

    def adb(self, _executable, args):
        self.requests.append(args)
        if args == ["devices", "-l"]:
            data = b"List of devices attached\nemulator-5554 device transport_id:11\n"
        elif args == ["-t", "11", "shell", "cat", "/proc/sys/kernel/random/boot_id"]:
            data = BOOT + b"\n"
        elif args[:3] == ["-t", "11", "exec-out"] and args[3].endswith('exec screencap -d "$physical" -p'):
            phase = self.transient.pop(0) if self.transient else self.phase
            self.captures.append((phase, None))
            data = b"518|a11:4321:u0a10178\n" + self.pngs[phase]
        elif args[:3] == ["-t", "11", "shell"] and args[3].endswith("exec input keyboard -d 0 keyevent 4"):
            self.sent_keys += 1
            assert '[ "$physical" = "518" ]' in args[3]
            if self.return_result == "normal":
                self.phase = {"room": "pause", "detail": "lobby"}[self.phase]
            elif self.return_result.startswith("transient_") and self.sent_keys == 1:
                self.transient = [self.return_result.removeprefix("transient_")]
            data = b""
        else:
            pytest.fail(f"Unmocked ADB operation: {args[:3]}")
        return subprocess.CompletedProcess(args, 0, data, b"")

    def capture(self):
        ticket = self.window.capture_bound_content()
        name, _ = self.captures[-1]
        self.captures[-1] = (name, ticket)
        # Existing HomeReturn still checks legacy page ROIs. This test adapter
        # gives it the same pixels from the bound capture, in that expected domain.
        assert np.array_equal(ticket.rgb, self.screens[name])
        return self.legacy_screens[name]

    def back(self):
        name, ticket = self.captures[0 if self.use_old_frame else -1]
        self.back_attempts.append((name, ticket))
        self.window.back_bound_content(ticket)

    def click(self, point):
        self.clicks.append((self.phase, point))
        self.phase = {"pause": "confirm", "confirm": "detail", "detail": "quick_menu",
                      "quick_menu": "lobby"}[self.phase]

    def matches(self, name, screen):
        return np.array_equal(frame_geometry.render_view(screen), self.screens[name])

    def announced_home(self):
        return any("页面=大厅 状态=已确认" in log for log in self.logs)


def test_home_return_bound_back_moves_real_room_to_archived_pause_and_preserves_handoff(assets):
    replay = _Replay(assets, return_result="normal")
    arrived = replay.home(stop_probe=lambda screen: replay.matches("pause", screen))

    assert replay.matches("pause", arrived)
    assert replay.sent_keys == 1 and replay.clicks == []
    assert [name for name, _ in replay.back_attempts] == ["room"]
    assert any(name == "pause" for name, _ in replay.captures)
    assert not replay.announced_home()
    assert any("接力点命中" in log for log in replay.logs)
    # Neither revisiting an old capture nor repeating its key is allowed.
    with pytest.raises(SceneEvidenceUnconfirmed):
        replay.window.back_bound_content(replay.back_attempts[0][1])
    assert replay.sent_keys == 1


def test_home_return_hands_lobby_back_only_after_two_stable_real_screens(assets):
    replay = _Replay(assets, return_result="normal")
    arrived = replay.home()

    assert replay.matches("lobby", arrived)
    assert replay.announced_home()
    assert [name for name, _ in replay.clicks][:2] == ["pause", "confirm"]
    assert replay.captures[-2][0] == replay.captures[-1][0] == "lobby"
    assert replay.sent_keys >= 1
    assert len({id(ticket) for _, ticket in replay.back_attempts}) == replay.sent_keys


@pytest.mark.parametrize("landing", ["no_change", "transient_lobby", "transient_invalid", "transient_unknown"])
def test_home_return_never_reports_success_when_back_has_no_stable_arrival(assets, landing):
    replay = _Replay(assets, return_result=landing)
    with pytest.raises(RuntimeError, match="页面都没有变化"):
        replay.home()

    assert not replay.announced_home()
    assert replay.sent_keys in (2, 3)
    assert len({id(ticket) for _, ticket in replay.back_attempts}) == replay.sent_keys
    if landing == "no_change":
        assert replay.sent_keys == 2
        assert not any("点击验收=生效" in log for log in replay.logs)
    else:
        fleeting = landing.removeprefix("transient_")
        assert sum(name == fleeting for name, _ in replay.captures) == 1
        if fleeting in {"lobby", "invalid"}:
            # The existing verifier can count a changed observation as an ACK;
            # the full flow still requires two stable lobby frames to succeed.
            assert any("点击验收=生效" in log and f"到={fleeting}" in log for log in replay.logs)
    assert any("返回验收=无效" in log for log in replay.logs)


def test_home_return_never_sends_back_using_the_previous_capture_ticket(assets):
    replay = _Replay(assets, return_result="normal", use_old_frame=True)
    with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
        replay.home()
    assert replay.sent_keys == 0
    assert len(replay.captures) == 2  # genuine route stability capture invalidated the first
    assert not replay.announced_home()


def test_home_return_manual_stop_after_capture_emits_no_key(assets):
    replay = _Replay(assets, return_result="normal", stop_after=2)
    with pytest.raises(ManualStop):
        replay.home()
    assert replay.sent_keys == 0 and replay.back_attempts == []
    assert not replay.announced_home()
