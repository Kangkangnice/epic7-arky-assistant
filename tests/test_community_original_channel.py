"""Exercise the original-only factory with the real community channel switch."""

import re
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import PORTRAIT_PIXELS, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7 import community as cm
from auto_game_unified.games.epic7.community import attach_dual_channel
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.tests.fixture_images import read_rgb_fixture, require_original_frame
from auto_game_unified.tests.test_shared_pc_business_replay import _frame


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

    runtime = main._build_runtime("community", False)
    switch = attach_dual_channel(runtime, phone)
    guard = Mock(side_effect=lambda _runtime, frame: (frame, False))
    runtime.set_capture_guard(guard)
    history = Mock()
    monkeypatch.setattr(runtime, "failure_history", history)
    return runtime, switch, phone, window, portrait, landscape, guard, history


def test_both_channels_publish_original_frames_and_use_matching_coordinates(channels):
    runtime, switch, phone, window, portrait, landscape, guard, history = channels
    assert runtime.capture() is landscape
    runtime.click((1700, 548), "enter-portrait")
    window.click_content.assert_called_once_with((1700, 548))
    assert history.record_operation.call_args.kwargs["point_coordinate_space"] == "game_content_px"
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
    runtime.click((100, 198), "again-landscape")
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
    with pytest.raises(SceneEvidenceUnconfirmed, match="游戏内容外"):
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

def _replay_community_original(monkeypatch, tmp_path):
    nav = "epic7_navigation"
    def portrait_frame(name):
        path = main.ROOT / "tests" / "fixtures" / "epic7_community" / f"{name}.png"
        return read_rgb_fixture(path)

    stages = (
        (_frame(nav, "lobby_activity_entry_live_20261006"), "进入活动", "landscape", "click"),
        (_frame(nav, "activity_menu_shifted_live_20261007"), "选中更多精彩活动", "landscape", "click"),
        (_frame(nav, "activity_web_promo_live_20261006"), "打开网页活动列表", "landscape", "click"),
        (_frame(nav, "web_activity_list_live_20261006"), "enter_community", "landscape", "click"),
        (portrait_frame("network_error_live_20261006"), "refresh_community_page", "portrait", "swipe"),
        (portrait_frame("feed_before_signin_live_20261007"), "tap_signin", "portrait", "click"),
        (portrait_frame("signin_success_live_20261007"), "ack_signin_done", "portrait", "click"),
        (portrait_frame("feed_after_signin_live_20261007"), "goto_tasks_via_exchange", "portrait", "click"),
        (portrait_frame("exchange_before_redeem_live_20261007"), "goto_tasks_card", "portrait", "click"),
        (portrait_frame("tasks_all_done_live_20261006"), "goto_exchange", "portrait", "click"),
        (portrait_frame("exchange_before_redeem_live_20261007"), "leave_exchange", "portrait", "click"),
        (_frame(nav, "web_activity_list_live_20261006"), "受控返回大厅", "landscape", "back"),
        (_frame(nav, "activity_web_promo_live_20261006"), "受控返回大厅", "landscape", "back"),
        (_frame(nav, "lobby_activity_entry_live_20261006"), None, "landscape", None),
    )
    position = 0
    ticks = 0
    logs = []
    observed = []

    def capture(channel):
        nonlocal ticks
        ticks += 1
        assert ticks < 450, (position, logs[-14:])
        frame, _, expected_channel, _ = stages[position]
        assert expected_channel == channel
        expected_shape = (1080, 1920, 3) if channel == "landscape" else (1920, 1080, 3)
        assert frame.shape == expected_shape
        return frame.copy()

    def accept(channel, kind, *coordinates):
        nonlocal position
        _, action, wanted_channel, wanted_kind = stages[position]
        found = re.search(r"动作=(\S+)", logs[-1])
        assert found is not None, logs[-1]
        assert (found.group(1), channel, kind) == (action, wanted_channel, wanted_kind), logs[-16:]
        observed.append((action, coordinates))
        position += 1

    class Window(cm.Epic7Window):
        adb_client = None
        def __init__(self):
            pass

        def ensure_input_channel(self):
            pass

        def bind_task_input(self, _check_stop):
            pytest.fail("community must use its own dual-channel input")

        def capture_content(self):
            return capture("landscape")

        def click_content(self, point):
            accept("landscape", "click", point)

        def back(self):
            accept("landscape", "back")

    monkeypatch.setattr(main, "Epic7Window", Window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: lambda: False)
    real_factory = main._build_runtime

    def instrumented_factory(*args, **kwargs):
        runtime = real_factory(*args, **kwargs)
        runtime._emit = logs.append
        runtime._monotonic = lambda: ticks / 4
        return runtime

    monkeypatch.setattr(main, "_build_runtime", instrumented_factory)

    class Portrait:
        def __init__(self, window):
            assert isinstance(window, Window)
            self._window = window

        def set_event_sink(self, _sink):
            pass

        def capture(self):
            return capture("portrait")

        def click(self, point):
            accept("portrait", "click", point)

        def swipe(self, start, end, ms):
            accept("portrait", "swipe", start, end, ms)

        def is_portrait(self):
            return stages[position][2] == "portrait"

    monkeypatch.setattr(cm, "PortraitChannel", Portrait)
    spec = get_mode("community")
    result = main.run_mode(
        spec=spec, dry_run=False, max_cycles=1, start_state=spec.default_state,
        window_backend="emulator", params={"redeem_energy": "no", "redeem_stone": "no"},
        sleep=lambda _: None,
    )
    assert result.completed_cycles == 1 and result.closeout_warning is None, logs[-40:]
    assert result.note == "已确认签到；任务页显示 2/2 项已完成"
    assert position == len(stages) - 1
    dispatched = dict(observed)
    assert dispatched["enter_community"] == ((1679, 205),)
    assert dispatched["refresh_community_page"] == ((540, 560), (540, 1560), 400)
    assert dispatched["tap_signin"] == ((240, 538),)
    assert dispatched["leave_exchange"] == ((989, 123),)
    assert any("收尾=已回到首页" in line for line in logs)


def test_original_community_waits_for_web_entry_and_confirmed_return():
    spec = get_mode("community")
    factory = spec.build_machine
    templates = main.ROOT / "games" / "epic7" / "templates"
    machine = factory(templates, cm.CommunityState.WEB_ENTRY.value)
    unrelated = _frame("epic7_navigation", "lobby_sanctuary_pc_live_20261203_noon")
    portal = _frame("epic7_navigation", "web_activity_list_live_20261006")
    assert machine.next_action(unrelated) is None
    assert machine.state is cm.CommunityState.WEB_ENTRY
    entry = machine.next_action(portal)
    assert entry is not None and entry.name == "enter_community"
    assert entry.frame_size == (1920, 1080)
    x, y = entry.point
    assert 1620 <= x <= 1732 and 193 <= y <= 215
    assert frame_geometry.is_content_point(entry.point)
    assert machine.next_action(unrelated) is None

    machine.state = cm.CommunityState.CLOSING
    assert machine.next_action(unrelated) is None
    assert machine.completed_cycles == 0
    assert machine.next_action(portal) is None
    assert machine.completed_cycles == 1


def test_community_entry_does_not_guess_on_unrecognized_landscape():
    templates = main.ROOT / "games" / "epic7" / "templates"
    machine = cm.build_community_machine(templates, cm.CommunityState.WEB_ENTRY.value)
    unrelated = _frame("epic7_navigation", "lobby_sanctuary_pc_live_20261203_noon")
    assert machine.next_action(unrelated) is None
    assert machine.state is cm.CommunityState.WEB_ENTRY


def test_horizontal_entry_point_is_recomputed_after_orientation_round_trip(channels):
    runtime, switch, phone, window, portrait_channel, _landscape, _guard, history = channels
    templates = main.ROOT / "games" / "epic7" / "templates"
    portal = _frame("epic7_navigation", "web_activity_list_live_20261006").copy()
    machine = cm.build_community_machine(
        templates, cm.CommunityState.WEB_ENTRY.value,
    )
    action = machine.next_action(portal)
    assert action is not None and action.frame_size == (1920, 1080)
    assert frame_geometry.is_content_point(action.point)

    window.capture_content.return_value = portal
    assert runtime.capture() is portal
    runtime.click(action.point, action.name)
    window.click_content.assert_called_once_with(action.point)
    assert history.record_operation.call_args.kwargs["point_coordinate_space"] == "game_content_px"

    phone.is_portrait.return_value = True
    switch.expect("portrait")
    assert runtime.capture() is portrait_channel
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.click(action.point, action.name)

    phone.is_portrait.return_value = False
    switch.expect("landscape")
    shifted = np.zeros_like(portal)
    shifted[:, 8:] = portal[:, :-8]
    window.capture_content.return_value = shifted
    assert runtime.capture() is shifted
    machine.state = cm.CommunityState.WEB_ENTRY
    next_action = machine.next_action(shifted)
    assert next_action is not None and next_action.frame_size == (1920, 1080)
    template = cm.load_template(
        str(main.ROOT / "games" / "epic7" / "templates" / "navigation" / "web_community.png"),
    )
    from auto_game_unified.games.epic7.evidence.community_entry import (
        locate_original_web_community,
    )
    expected = locate_original_web_community(shifted, template)
    assert expected is not None
    assert next_action.point == expected.center
    assert next_action.point != action.point
    window.click_content.reset_mock()
    runtime.click(next_action.point, next_action.name)
    window.click_content.assert_called_once_with(next_action.point)
    assert history.record_operation.call_args.kwargs["point_coordinate_space"] == "game_content_px"

def test_community_portrait_untouched_and_return_uses_plain_landscape(monkeypatch, tmp_path):
    portrait_pixels = np.zeros((1920, 1080, 3), dtype=np.uint8)
    portrait_pixels[1900, 110] = (175, 8, 30)
    raw = _frame("epic7_sanctuary", "lobby_entry").copy()
    require_original_frame(monkeypatch, allow_portrait=True)
    window = Mock()
    window.capture_content.return_value = raw
    window.capture.side_effect = AssertionError("unexpected alternate capture channel")
    monkeypatch.setattr(main, "Epic7Window", lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)
    runtime = main._build_runtime("sanctuary", dry_run=False, window_backend="emulator")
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



def test_community_signin_tasks_and_return(monkeypatch, tmp_path):
    require_original_frame(monkeypatch, allow_portrait=True)
    _replay_community_original(monkeypatch, tmp_path)
