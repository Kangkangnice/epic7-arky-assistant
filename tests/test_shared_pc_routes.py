"""Check the real PC route assembly without a game window or input."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import cv2
import pytest

from auto_game_unified import main as entry
from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.desktop.catalog import ROUTES
from auto_game_unified.desktop.controller import DesktopController
from auto_game_unified.games.epic7 import navigation
from auto_game_unified.games.epic7.modes import MODE_SPECS, PC_ONLY_ROUTES


TEMPLATE_ROOT = (entry.ROOT / "games" / "epic7" / "templates").resolve()
SHARED_ROUTES = sorted(set(MODE_SPECS) - PC_ONLY_ROUTES - {
    "community",  # The game exposes this workflow in the emulator only.
})

# PC 正常入口可装配的共享路线和 PC 专属路线。
# ``hero_synthesis`` 除外（2026-12-01）：共享素材里没有列表页的满 SSS 判据，缺了它
# 列表页上的 SSS 英雄会被当材料合掉，所以装配期直接失败关闭，界面也不再放行。
PC_ASSEMBLED_ROUTES = sorted((set(SHARED_ROUTES) | PC_ONLY_ROUTES) - {"hero_synthesis"})


@pytest.fixture
def assembly(monkeypatch):
    runtime = MagicMock()
    runner_type = MagicMock()
    runner_type.return_value.run.return_value = 0
    closeout = MagicMock()

    def inspect_navigation_assets(_spec, _machine, navigator, _runtime, _home_return):
        # The navigator loads closeout templates lazily, before the first return step.
        navigator.return_home()

    enter_mode = MagicMock(side_effect=inspect_navigation_assets)
    monkeypatch.setattr(entry, "_build_runtime", MagicMock(return_value=runtime))
    monkeypatch.setattr(entry, "_enter_mode", enter_mode)
    monkeypatch.setattr(navigation, "return_home_v2", closeout)
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", matcher.ACTIVE_BACKEND)
    # A warm cache can hide template reads from an earlier legacy or shared run.
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    image_reads = []
    def track(reader):
        def track_image_read(filename, *args, **kwargs):
            path = Path(filename).absolute()
            if path.is_relative_to(TEMPLATE_ROOT):
                image_reads.append(path.relative_to(TEMPLATE_ROOT))
            return reader(filename, *args, **kwargs)

        return track_image_read

    # 非 ASCII 工作区使用字节解码，两个真实读取入口都须检查。
    monkeypatch.setattr(cv2, "imread", track(cv2.imread))
    monkeypatch.setattr(matcher, "_imdecode_bytes", track(matcher._imdecode_bytes))

    def assemble(route):
        spec = replace(MODE_SPECS[route], runner_type=runner_type)
        entry.run_mode(
            spec=spec,
            dry_run=False,
            max_cycles=1,
            start_state=spec.default_state,
            window_backend="pc",
            sleep=lambda _seconds: None,
        )

    return assemble, image_reads, runtime, enter_mode, runner_type, closeout


def _pc_overrides(paths):
    return [path for path in paths if "pc" in {part.casefold() for part in path.parts}]


@pytest.mark.parametrize("route", PC_ASSEMBLED_ROUTES)
def test_pc_route_assembles_without_reading_overrides_by_default(monkeypatch, assembly, route):
    assemble, reads, runtime, enter_mode, runner_type, closeout = assembly
    monkeypatch.delenv("EPIC7_PC_OVERLAY_OFF", raising=False)

    assemble(route)

    assert reads
    assert _pc_overrides(reads) == []
    runtime.set_capture_guard.assert_called_once()
    if MODE_SPECS[route].needs_navigation:
        enter_mode.assert_called_once()
        closeout.assert_called_once()
    runner_type.return_value.run.assert_called_once_with(max_cycles=1)
    runtime.capture.assert_not_called()
    runtime.click.assert_not_called()


def test_pc_route_without_original_machine_stops_before_input(monkeypatch, assembly):
    route = "story"
    match = "主线没有登记原图状态机"
    monkeypatch.setitem(MODE_SPECS, route, replace(MODE_SPECS[route], build_content_machine=None))
    assemble, reads, runtime, enter_mode, runner_type, closeout = assembly
    monkeypatch.delenv("EPIC7_PC_OVERLAY_OFF", raising=False)

    with pytest.raises(SceneEvidenceUnconfirmed, match=match):
        assemble(route)

    assert _pc_overrides(reads) == []
    enter_mode.assert_not_called()
    closeout.assert_not_called()
    runner_type.assert_not_called()
    runtime.capture.assert_not_called()
    runtime.click.assert_not_called()


@pytest.mark.parametrize("route", PC_ASSEMBLED_ROUTES)
def test_shared_route_is_runnable_from_the_pc_task_center(tmp_path, route):
    from auto_game_unified.desktop.worker import WorkerController

    controller = DesktopController(worker=WorkerController(repo_parent=tmp_path))
    controller.select_backend("pc")
    controller.toggle(route, True)

    runnable, skipped = controller.resolve_plan()

    assert dict(runnable) == {route: MODE_SPECS[route].default_cycles}
    assert skipped == ()


def test_shared_routes_cover_the_pc_task_center_catalog():
    assert set(PC_ASSEMBLED_ROUTES) | {"hero_synthesis"} == {
        route.mode for route in ROUTES if route.selectable and route.visible_on("pc")
    }


def test_pc_hero_synthesis_is_selectable_and_needs_no_pc_only_notes():
    """2026-12-01 起英雄合成在 PC 上放开：名单里有它，界面不再写「不可用」。

    放开的安全边界在分类层：PC 没有列表页满 SSS 判据时一律返回未知并收工，
    不会退化成「按普通英雄合成」。
    """
    from auto_game_unified.desktop.catalog import PC_READY_ROUTES, unavailable_note

    assert "hero_synthesis" in PC_READY_ROUTES
    assert unavailable_note("hero_synthesis", "pc") == ""
    assert unavailable_note("hero_synthesis", "emulator") == ""
