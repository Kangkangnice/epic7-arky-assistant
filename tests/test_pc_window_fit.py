import pytest

from auto_game_unified.core.pc_window_fit import (
    Rect, WindowState, RENDER_SIZE, can_convert_window, fitted_rect, remove_decorations, stable_geometry,
)


_DISPLAY = Rect(-1920, 120, 1920, 1080)
_CLIENT = Rect(-1911, 158, 1902, 1033)


def state(*, style=0x16CF0000, outer=_DISPLAY, client=_CLIENT, monitor=_DISPLAY):
    return WindowState(style, 0x40110, outer, client, monitor)


@pytest.mark.parametrize("outer,client,monitor,expected", [
    (Rect(-1920, 120, 1920, 1080), Rect(-1911, 158, 1902, 1033),
     Rect(-1920, 120, 1920, 1080), True),
    (Rect(-1920, 120, 1920, 1080), Rect(-1911, 158, 1902, 1033),
     Rect(-2560, 0, 2560, 1440), False),
    (Rect(0, 0, 1280, 720), Rect(9, 38, 1262, 673), Rect(0, 0, 1920, 1080), True),
    (Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), False),
    (Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1033), Rect(0, 0, 1920, 1079), False),
    # Width-only limit (normal/125% equivalent physical frame sizes).
    (Rect(-1920, 120, 1920, 1127), Rect(-1911, 158, 1902, 1080),
     Rect(-1920, 120, 1920, 1200), True),
    (Rect(0, 0, 1920, 1140), Rect(12, 48, 1896, 1080),
     Rect(0, 0, 1920, 1200), True),
    # Height-only limit, and sufficient room for a normal window.
    (Rect(0, 0, 1938, 1080), Rect(9, 38, 1920, 1033),
     Rect(0, 0, 2560, 1080), True),
    (Rect(0, 0, 1938, 1127), Rect(9, 38, 1920, 1080),
     Rect(0, 0, 2560, 1440), False),
    # A physical decorated-frame limit remains when the game clamps the other axis.
    (Rect(0, 0, 1920, 1100), Rect(9, 38, 1902, 1053),
     Rect(0, 0, 1920, 1200), True),
    (Rect(0, 0, 1920, 1080), Rect(9, 38, 1902, 1033),
     Rect(0, 0, 1920, 1200), True),
    # A work-area or application limit can keep both axes below the monitor size.
    (Rect(0, 0, 1900, 1080), Rect(9, 38, 1882, 1033),
     Rect(0, 0, 1920, 1200), True),
    (Rect(0, 0, 1920, 1080), Rect(9, 38, 1902, 1033),
     Rect(0, 0, 2000, 1080), True),
    (Rect(0, 0, 1900, 1040), Rect(9, 38, 1882, 993),
     Rect(0, 0, 2000, 1080), True),
    # If the monitor can hold the native decorated client, a game clamp is not a reason to convert.
    (Rect(0, 0, 1900, 1040), Rect(9, 38, 1882, 993),
     Rect(0, 0, 2560, 1440), False),
    (Rect(0, 0, 1900, 1040), Rect(9, 38, 1882, 993),
     Rect(0, 0, 1919, 1080), False),
    # Oversized client or displaced window cannot qualify.
    (Rect(0, 0, 1920, 1150), Rect(9, 38, 1902, 1103),
     Rect(0, 0, 1920, 1200), False),
    (Rect(-1, 0, 1920, 1127), Rect(8, 38, 1902, 1080),
     Rect(0, 0, 1920, 1200), False),
])
def test_fallback_requires_physical_decorated_limit(outer, client, monitor, expected):
    assert can_convert_window(state(outer=outer, client=client, monitor=monitor)) is expected


def test_uncaptioned_window_cannot_be_conversion_source():
    assert not can_convert_window(state(style=0x16000000))


def test_removes_only_decoration_and_keeps_unrelated_style_bits():
    style, exstyle = remove_decorations(state(style=0x16CF0000 | 0x100))
    assert style == 0x16000000 | 0x100
    assert exstyle == 0x40010


def test_stability_rejects_one_good_sample_followed_by_rebound():
    good = state(style=0x16000000, client=Rect(-1920, 120, *RENDER_SIZE))
    frames = iter((good, state(), good))
    assert stable_geometry(lambda: next(frames), lambda _: None, lambda x: x == good,
                           attempts=3) is None


def test_child_session_reads_same_record_but_cannot_author_or_restore(tmp_path):
    from auto_game_unified.core.pc_window_fit import Binding, Placement, Recovery
    from auto_game_unified.core.pc_window_recovery import WindowSession

    frame = state(style=0x16000000, client=Rect(-1920, 120, *RENDER_SIZE))
    binding = Binding(7, 123, 9, 42.0, "stove", frame.monitor, "display2")
    record = Recovery("owner", "marker", binding,
                      Placement(0, 3, (0, 0), (0, 0), (12, 60, 810, 540)),
                      0x16CF0000, 0x40110, frame.style, frame.exstyle, "ready")
    with (tmp_path / "ownership").open("wb") as handle:
        parent = WindowSession(tmp_path, "owner", handle)
        child = WindowSession(tmp_path, "owner")
        parent.write(record)
        assert child.read() == record
        assert record.accepts(binding, frame, marker_present=True)
        assert not record.accepts(binding, frame, marker_present=False)
        with pytest.raises(RuntimeError, match="不能"):
            child.write(record)
        with pytest.raises(RuntimeError, match="不能"):
            child.clear()
        parent.clear()
        assert child.read() is None


def test_binding_rejects_process_or_display_change_and_pending_recovery():
    from dataclasses import replace

    from auto_game_unified.core.pc_window_fit import Binding, Placement, Recovery

    frame = state(style=0x16000000, client=Rect(-1920, 120, *RENDER_SIZE))
    binding = Binding(7, 123, 9, 42.0, "stove", frame.monitor, "display2")
    record = Recovery("owner", "marker", binding,
                      Placement(0, 3, (0, 0), (0, 0), (12, 60, 810, 540)),
                      0x16CF0000, 0x40110, frame.style, frame.exstyle, "ready")
    for change in (replace(binding, started=43.0), replace(binding, hwnd=8),
                   replace(binding, display="display1")):
        assert not record.accepts(change, frame, marker_present=True)
    assert not replace(record, phase="verify").accepts(binding, frame, marker_present=True)
    assert not replace(record, phase="restore").accepts(binding, frame, marker_present=True)


@pytest.fixture(params=["stove", "steam"])
def managed_window(request, tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import numpy as np

    from auto_game_unified.core.pc_client_rules import PC_CLIENTS
    from auto_game_unified.core.pc_window import Epic7PcWindow
    from auto_game_unified.core.pc_window_fit import Binding, Placement
    from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session

    game = Epic7PcWindow(sleep_fn=lambda _: None)
    api = game._user32 = MagicMock()
    normal = Rect(-1910, 160, 1350, 800)
    placement = Placement(0, 3, (0, 0), (0, 0), (-1910, 150, -560, 950))
    fitted = SimpleNamespace(outer=normal, style=0x17CF0000, exstyle=0x40110, marker=None,
                             zoomed=True, denied=False, closed=False, rebound=False)
    rule = next(rule for rule in PC_CLIENTS if rule.key == request.param)
    binding = Binding(123, 45, 67, 1.0, rule.key, _DISPLAY, "display-test")
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[10:200, 20:500] = 255

    def measure(hwnd, *, require_projection=False):
        del hwnd, require_projection
        r = fitted.outer
        if fitted.style & 0x00C00000:
            return Rect(r.left + 9, r.top + 38, r.width - 18, r.height - 47)
        return r

    def configure_pos(_hwnd, _stack, x, y, w, h, _flags):
        if fitted.denied and w and h:
            return 0
        if w and h:
            fitted.outer = (Rect(x, y, w + 270, h + 152) if fitted.rebound
                            and not fitted.style & 0x00C00000 else Rect(x, y, w, h))
        return 1

    def apply_style(_hwnd, index, value):
        field = "style" if index == -16 else "exstyle"
        old = getattr(fitted, field)
        setattr(fitted, field, value.value & 0xFFFFFFFF)
        return old

    def restore_state(_hwnd, saved):
        assert saved._obj.show == 3
        fitted.zoomed = True
        fitted.style |= 0x01000000
        fitted.outer = normal
        return 1

    def show_normal(*_args):
        fitted.zoomed = False
        fitted.style &= ~0x01000000
        return 1

    def get_class(_hwnd, name, _size):
        name.value = "GLFW30"
        return 6

    api.GetClassNameW.side_effect = get_class
    api.SetPropW.side_effect = lambda _, name, _value: setattr(fitted, "marker", name) or 1
    api.GetPropW.side_effect = lambda _, name: fitted.marker == name
    api.RemovePropW.side_effect = lambda _, name: setattr(fitted, "marker", None) or 1
    api.GetWindowLongW.side_effect = lambda _, i: fitted.style if i == -16 else fitted.exstyle
    api.SetWindowLongW.side_effect = apply_style
    api.SetWindowPos.side_effect = configure_pos
    api.IsWindow.side_effect = lambda _: not fitted.closed
    api.IsIconic.return_value = False
    api.IsZoomed.side_effect = lambda _: fitted.zoomed
    api.ShowWindow.side_effect = show_normal
    api.SetWindowPlacement.side_effect = restore_state
    api.PostMessageW.return_value = 1
    monkeypatch.setattr(game, "_physical_pixels", nullcontext)
    monkeypatch.setattr(game, "_all_windows", lambda: [(123, rule.window_titles[-1], rule.executable)])
    monkeypatch.setattr(game, "_binding", lambda _: binding)
    monkeypatch.setattr(game, "_content_owner", lambda _: (binding.pid, binding.thread, binding.started))
    monkeypatch.setattr(game, "_rect", measure)
    monkeypatch.setattr(game, "_outer_rect", lambda _: fitted.outer)
    monkeypatch.setattr(game, "_placement", lambda _: placement)
    monkeypatch.setattr(game, "_ensure_input_allowed", lambda _: None)
    monkeypatch.setattr(game, "_capture_client_wgc", lambda _: screen)
    with (tmp_path / "ownership").open("wb") as handle:
        parent = WindowSession(tmp_path, "test", handle)
        configure_desktop_session(parent)
        try:
            yield game, parent, fitted
        finally:
            configure_desktop_session(None)


@pytest.mark.parametrize("notification_state", [2, 3, 4])
def test_managed_fit_preflight_recheck_and_restoration(managed_window, monkeypatch, notification_state):
    import ctypes
    from unittest.mock import Mock

    from auto_game_unified.desktop.preflight import run_preflight

    game, session, window = managed_window
    notification = 5

    def query_state(ref):
        ctypes.cast(ref, ctypes.POINTER(ctypes.c_int)).contents.value = notification
        return 0

    shell_query = Mock(side_effect=query_state)
    monkeypatch.setattr(ctypes.windll.shell32, "SHQueryUserNotificationState", shell_query)
    report = run_preflight(window_backend="pc", pc_window_factory=lambda: game, platform_name="Windows")
    assert report.can_start, report.message
    record = session.read()
    assert record.phase == "ready"
    # Windows may change its notification state after a successful detection.
    notification = notification_state
    assert game.can_restore_fitted_window()
    assert game.ensure_render_size().after == _DISPLAY
    assert session.read() == record
    game.click_content((1919, 1079))
    game._user32.PostMessageW.assert_called()
    game._user32.SetForegroundWindow.assert_not_called()
    game.close()
    assert session.read() == record
    game.restore_desktop_window()
    assert session.read() is None
    assert window.zoomed and window.style == 0x17CF0000 and window.exstyle == 0x40110
    assert window.marker is None
    game.restore_desktop_window()
    game._user32.SetWindowPlacement.assert_called_once()
    shell_query.assert_not_called()


def test_unverified_window_class_is_not_converted(managed_window):
    from auto_game_unified.desktop.preflight import run_preflight

    game, session, window = managed_window
    game._user32.GetClassNameW.side_effect = None
    game._user32.GetClassNameW.return_value = 0
    report = run_preflight(window_backend="pc", pc_window_factory=lambda: game, platform_name="Windows")
    assert not report.can_start
    assert session.read() is None and window.zoomed
    assert window.style == 0x17CF0000 and window.exstyle == 0x40110
    game._user32.SetWindowLongW.assert_not_called()
    game._user32.PostMessageW.assert_not_called()


def test_first_background_capture_failure_rolls_back(managed_window, monkeypatch):
    from auto_game_unified.desktop.preflight import run_preflight

    game, session, window = managed_window

    def broken():
        raise RuntimeError("mock capture failure")

    monkeypatch.setattr(game, "capture_content", broken)
    report = run_preflight(window_backend="pc", pc_window_factory=lambda: game, platform_name="Windows")
    assert not report.can_start and "mock capture failure" in report.message
    assert session.read() is None and window.zoomed
    assert window.style == 0x17CF0000 and window.exstyle == 0x40110


@pytest.mark.parametrize("failure", ["denied", "rebound"])
def test_failed_resize_does_not_leave_a_borderless_window(managed_window, failure):
    game, session, window = managed_window
    setattr(window, failure, True)
    with pytest.raises(RuntimeError, match="窗口调整失败"):
        game.ensure_render_size()
    assert session.read() is None and window.zoomed
    assert window.style == 0x17CF0000 and window.exstyle == 0x40110
    if failure == "denied":
        game._user32.SetWindowLongW.assert_not_called()


def test_restart_recovers_but_cannot_adopt_and_recycled_handle_is_ignored(managed_window):
    from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session

    game, previous_owner, window = managed_window
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    with (previous_owner.path.parent / "replacement.lock").open("wb") as handle:
        restarted = WindowSession(previous_owner.path.parent, "new-session", handle)
        configure_desktop_session(restarted)
        with pytest.raises(RuntimeError, match="会话"):
            game.ensure_render_size()
        game.restore_desktop_window()
        assert restarted.read() is None
        game._user32.SetWindowPlacement.assert_called_once()
        game.ensure_render_size()
        game.finish_window_probe(passed=True)
        window.marker = None
        game._user32.SetWindowPlacement.reset_mock()
        game.restore_desktop_window()
        game._user32.SetWindowPlacement.assert_not_called()
        assert restarted.read() is None


def test_child_cannot_use_provisional_geometry_or_restore_on_close(managed_window, monkeypatch):
    from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session

    game, parent, window = managed_window
    game.ensure_render_size()
    assert parent.read().phase == "verify"
    child = WindowSession(parent.path.parent, parent.token)
    monkeypatch.setattr(child, "parent_alive", lambda: True)
    configure_desktop_session(child)
    with pytest.raises(RuntimeError, match="尚未验证"):
        game.click_content((100, 200))
    game._user32.PostMessageW.assert_not_called()
    configure_desktop_session(parent)
    game.finish_window_probe(passed=True)
    child.approved = parent.approved
    configure_desktop_session(child)
    assert game.ensure_render_size().after == _DISPLAY
    game.close()
    game.restore_desktop_window()
    assert parent.read().phase == "ready"
    assert not window.zoomed
    game._user32.SetWindowPlacement.assert_not_called()


@pytest.mark.parametrize("replacement_hwnd", [456, 123], ids=["new-hwnd", "reused-hwnd"])
def test_manual_check_after_game_restart_does_not_apply_old_placement(
    managed_window, monkeypatch, replacement_hwnd,
):
    from dataclasses import replace

    from auto_game_unified.desktop.preflight import run_preflight

    game, owner, state = managed_window
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    old = owner.read()
    old_placement = old.placement
    new_placement = replace(old_placement, show=1, normal=(-1700, 210, -800, 800))
    api = game._user32
    state.marker = None
    state.style, state.exstyle, state.zoomed = 0x16CF0000, 0x40110, False
    state.outer = Rect(-1700, 210, 900, 590)
    monkeypatch.setattr(game, "_find_window", lambda: replacement_hwnd)
    monkeypatch.setattr(game, "_binding", lambda hwnd: replace(old.binding, hwnd=hwnd, started=2.0))
    monkeypatch.setattr(game, "_placement", lambda _: new_placement)

    result = run_preflight(window_backend="pc", pc_window_factory=lambda: game,
                           platform_name="Windows", pc_manual_check=True)
    assert result.can_start, result.message
    assert owner.read().binding.hwnd == replacement_hwnd
    assert owner.read().placement == new_placement
    api.SetWindowPlacement.assert_not_called()


@pytest.mark.parametrize("previous_phase", ["ready", "restore"])
def test_manual_check_reuses_the_users_new_windowed_placement(
    managed_window, monkeypatch, previous_phase,
):
    from dataclasses import replace

    from auto_game_unified.desktop.preflight import run_preflight

    game, owner, state = managed_window
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    old = owner.read()
    owner.write(replace(old, phase=previous_phase))
    new_placement = replace(old.placement, show=1, normal=(-1810, 190, -600, 940))
    state.style, state.exstyle, state.zoomed = 0x16CF0000, 0x40110, False
    state.outer = Rect(-1810, 190, 1210, 750)
    monkeypatch.setattr(game, "_placement", lambda _: new_placement)

    result = run_preflight(window_backend="pc", pc_window_factory=lambda: game,
                           platform_name="Windows", pc_manual_check=True)
    assert result.can_start, result.message
    assert owner.read().marker != old.marker
    assert owner.read().placement == new_placement
    game._user32.SetWindowPlacement.assert_not_called()


def test_manual_check_does_not_adopt_an_external_fullscreen_after_restart(managed_window):
    from auto_game_unified.desktop.preflight import run_preflight

    game, owner, state = managed_window
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    state.marker = None
    game._user32.SetWindowPos.reset_mock()

    result = run_preflight(window_backend="pc", pc_window_factory=lambda: game,
                           platform_name="Windows", pc_manual_check=True)
    assert not result.can_start and "全屏" in result.message
    assert owner.read() is None
    game._user32.SetWindowPos.assert_not_called()
    game._user32.SetWindowPlacement.assert_not_called()


def test_start_recheck_does_not_take_over_restarted_game(managed_window, monkeypatch):
    from auto_game_unified.desktop.preflight import run_preflight

    game, owner, state = managed_window
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    old = owner.read()
    state.marker = None
    monkeypatch.setattr(game, "_find_window", lambda: 456)
    game._user32.SetWindowPos.reset_mock()

    result = run_preflight(window_backend="pc", pc_window_factory=lambda: game,
                           platform_name="Windows", pc_manual_check=False)
    assert not result.can_start
    assert owner.read() == old
    game._user32.SetWindowPos.assert_not_called()
    game._user32.SetWindowPlacement.assert_not_called()


def test_running_worker_never_rebinds_after_window_replacement(managed_window, monkeypatch):
    from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session

    game, owner, _ = managed_window
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    child = WindowSession(owner.path.parent, owner.token)
    child.approved = owner.approved
    monkeypatch.setattr(child, "parent_alive", lambda: True)
    configure_desktop_session(child)
    game.ensure_render_size()
    fresh = 456
    game._user32.PostMessageW.reset_mock()
    monkeypatch.setattr(game, "_find_window", lambda: fresh)
    with pytest.raises(RuntimeError, match="窗口已变化"):
        game.click_content((100, 200))
    fresh = 123
    with pytest.raises(RuntimeError, match="窗口已变化"):
        game.back()
    game._user32.PostMessageW.assert_not_called()
    assert owner.read().binding.hwnd == 123


def test_worker_preserves_approved_binding_for_an_ordinary_window(managed_window, monkeypatch):
    from dataclasses import replace

    from auto_game_unified.core.pc_window_recovery import (
        WINDOW_APPROVAL_ENV, apply_worker_session, configure_desktop_session, current_session,
    )

    game, owner, state = managed_window
    # A big monitor can contain a normal, already-sized client.
    state.style, state.zoomed = 0x16CF0000, False
    state.outer = Rect(0, 0, 1938, 1127)
    binding = replace(game._binding(123), monitor=Rect(0, 0, 2560, 1440))
    monkeypatch.setattr(game, "_binding", lambda _: binding)
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    assert owner.read() is None and owner.approved.marker is None
    env = {}
    apply_worker_session(env, pc=True)
    assert WINDOW_APPROVAL_ENV in env
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    configure_desktop_session(None)
    child = current_session()
    assert child is not None and not child.owns_window and child.approved == owner.approved
    configure_desktop_session(child)
    monkeypatch.setattr(child, "parent_alive", lambda: True)
    game.ensure_render_size()
    monkeypatch.setattr(game, "_binding", lambda _: replace(binding, started=88.0))
    with pytest.raises(RuntimeError, match="窗口已变化"):
        game.back()
    game._user32.PostMessageW.assert_not_called()


@pytest.mark.parametrize("monitor,decorated_size_limit", [
    (Rect(-1920, 120, 1920, 1200), None),
    (Rect(-2560, 120, 2560, 1080), None),
    (Rect(0, 0, 1920, 1200), (1920, 1080)),
    (Rect(0, 0, 2000, 1080), (1920, 1080)),
    (Rect(0, 0, 2000, 1080), (1900, 1040)),
])
def test_single_axis_fit_preflight_runtime_refresh_and_restoration(
    managed_window, monkeypatch, monitor, decorated_size_limit,
):
    from dataclasses import replace

    from auto_game_unified.desktop.preflight import run_preflight

    game, session, window = managed_window
    binding = replace(game._binding(123), monitor=monitor)
    monkeypatch.setattr(game, "_binding", lambda _: binding)
    target = fitted_rect(monitor)
    if decorated_size_limit is not None:
        window.outer = Rect(187, 68, 1216, 721)
        original_move = game._user32.SetWindowPos.side_effect

        def limit_decorated_size(hwnd, stack, x, y, w, h, flags):
            if window.style & 0x00C00000:
                w = min(w, decorated_size_limit[0])
                h = min(h, decorated_size_limit[1])
            return original_move(hwnd, stack, x, y, w, h, flags)

        game._user32.SetWindowPos.side_effect = limit_decorated_size
        assert game._rect(123).size == (1198, 674)

    # First calibrate the physical 1920x1080 canvas, then force the existing
    # stale-canvas redraw path before permitting runtime use.
    original_capture = game.capture_content
    import numpy as np

    stale = np.zeros((1080, 1920, 3), dtype=np.uint8)
    stale[:1040, :1900] = 150
    calls = 0

    def capture():
        nonlocal calls
        calls += 1
        return stale if calls <= 3 else original_capture()

    monkeypatch.setattr(game, "capture_content", capture)
    report = run_preflight(window_backend="pc", pc_window_factory=lambda: game, platform_name="Windows")
    assert report.can_start, report.message
    assert calls == 4
    record = session.read()
    assert record.phase == "ready" and record.binding.monitor == monitor
    assert window.outer == target
    # Actual runtime entrance rechecks the same fitted rectangle, not the full monitor.
    assert game.ensure_render_size().after == target
    game.click_content((1919, 1079))
    game._user32.PostMessageW.assert_called()
    game._user32.SetForegroundWindow.assert_not_called()
    game.restore_desktop_window()
    assert window.zoomed and window.marker is None and session.read() is None
    assert window.style == 0x17CF0000 and window.exstyle == 0x40110


def test_larger_monitor_windowed_resize_does_not_remove_decorations(managed_window, monkeypatch):
    from dataclasses import replace
    from auto_game_unified.desktop.preflight import run_preflight

    game, session, window = managed_window
    binding = replace(game._binding(123), monitor=Rect(-2560, 120, 2560, 1440))
    monkeypatch.setattr(game, "_binding", lambda _: binding)
    report = run_preflight(window_backend="pc", pc_window_factory=lambda: game, platform_name="Windows")
    assert report.can_start, report.message
    assert window.style & 0x00C00000 == 0x00C00000
    assert window.outer.size == (1938, 1127)
    game._user32.SetWindowLongW.assert_not_called()
    assert session.read() is None and session.approved.marker is None


def test_single_axis_fit_rejects_monitor_size_as_runtime_canvas(managed_window, monkeypatch):
    from dataclasses import replace

    game, session, window = managed_window
    monitor = Rect(-1920, 120, 1920, 1200)
    binding = replace(game._binding(123), monitor=monitor)
    monkeypatch.setattr(game, "_binding", lambda _: binding)
    assert game.ensure_render_size().after == fitted_rect(monitor)
    game.finish_window_probe(passed=True)
    window.outer = monitor
    with pytest.raises(RuntimeError, match="显示模式"):
        game.ensure_render_size()
    assert session.read().phase == "ready"
    game._user32.PostMessageW.assert_not_called()


@pytest.mark.parametrize("ready", [False, True])
def test_stale_probe_does_not_resize_ordinary_or_already_approved_windows(managed_window, monkeypatch, ready):
    """A stale frame is not permission to modify an ordinary or established window."""
    from dataclasses import replace
    import numpy as np
    from auto_game_unified.desktop import preflight

    game, session, window = managed_window
    if ready:
        game.ensure_render_size()
        game.finish_window_probe(passed=True)
        assert session.read().phase == "ready"
    else:
        window.style, window.zoomed = 0x16CF0000, False
        window.outer = Rect(0, 0, 1938, 1127)
        binding = replace(game._binding(123), monitor=Rect(0, 0, 2560, 1440))
        monkeypatch.setattr(game, "_binding", lambda _: binding)
        assert session.read() is None

    before = window.outer
    stale = np.zeros((1080, 1920, 3), dtype=np.uint8)
    stale[47:, :1902] = 128
    game._user32.SetWindowPos.reset_mock()
    game._user32.SetWindowLongW.reset_mock()
    monkeypatch.setattr(game, "capture_content", lambda: stale)
    monkeypatch.setattr(preflight, "sleep", lambda _: None)
    report = preflight.run_preflight(window_backend="pc", pc_window_factory=lambda: game,
                                     platform_name="Windows", pc_manual_check=not ready)
    assert report.error_code == "ENV-PC-005"
    assert not report.can_start
    assert window.outer == before
    game._user32.SetWindowPos.assert_not_called()
    game._user32.SetWindowLongW.assert_not_called()
    assert session.approved is None
    if ready:
        assert session.read().phase == "ready"
    else:
        assert session.read() is None


def test_new_provisional_canvas_redraw_still_rejects_lost_window_marker(managed_window):
    game, session, window = managed_window
    game.ensure_render_size()
    assert session.read().phase == "verify"
    window.marker = None
    game._user32.SetWindowPos.reset_mock()
    with pytest.raises(RuntimeError, match="尚未进入校准验证"):
        game.refresh_canvas()
    game._user32.SetWindowPos.assert_not_called()
