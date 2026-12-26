"""桌面控制器的无界面测试：勾选顺序、路线互斥、次数规则与 PC 输入通道。"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from auto_game_unified.core.pc_window import (
    PC_INPUT_BACKGROUND,
    PC_INPUT_FOREGROUND,
)
from auto_game_unified.desktop import catalog
from auto_game_unified.desktop.catalog import route_by_name
from auto_game_unified.desktop.controller import DesktopController
from auto_game_unified.desktop.session import SessionState
from auto_game_unified.desktop.worker import WorkerController


class _RecordingWorker:
    """只记录 `notice` / `start`，不真的开子进程。"""

    def __init__(self) -> None:
        self.running = False
        self.requests: list[object] = []
        self.notices: list[str] = []

    def notice(self, message: str) -> None:
        self.notices.append(message)

    def start(self, request: object) -> None:
        self.requests.append(request)


class DesktopControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # 只构造、不 start，所以默认的 subprocess.Popen 一次也不会被调用。
        self.controller = DesktopController(
            worker=WorkerController(repo_parent=Path(tmp.name))
        )

    def test_constructs_with_the_documented_defaults(self) -> None:
        """控制器可独立构造，默认使用后台输入。"""
        c = self.controller
        self.assertEqual(c.selected_backend, "emulator")
        self.assertEqual(c.pc_input_mode, PC_INPUT_BACKGROUND)
        # 默认不勾选路线；次数使用路线声明的默认值。
        self.assertEqual(c.selection, [])
        self.assertEqual(
            c.cycles["story"], route_by_name("story").default_cycles
        )
        # 没做环境检测前不能开跑。
        self.assertFalse(c.can_start)
        self.assertFalse(c.ready)

    def test_toggle_keeps_the_click_order(self) -> None:
        c = self.controller
        c.toggle("arena", True)
        c.toggle("story", True)
        self.assertEqual(c.selection, ["arena", "story"])
        self.assertEqual(
            c.plan(),
            (
                ("arena", route_by_name("arena").default_cycles),
                ("story", route_by_name("story").default_cycles),
            ),
        )

    def test_event_story_is_exclusive_in_both_directions(self) -> None:
        """活动剧情只能单独跑：起点是人工摆好的观看故事页，串在后面会被破坏。"""
        c = self.controller
        c.toggle("story", True)
        c.toggle("activity_story", True)
        self.assertEqual(c.selection, ["activity_story"])

        c.toggle("story", True)
        self.assertEqual(c.selection, ["story"])

    def test_expired_route_is_blocked_without_restoring_a_retired_route(self) -> None:
        """模拟一个过期卡片，保留通用过期语义的选择、恢复和执行准入回归。"""
        mode = "pet_adoption"
        routes = tuple(
            replace(route, expired=True) if route.mode == mode else route
            for route in catalog.ROUTES
        )
        with patch.object(catalog, "ROUTES", routes):
            route = route_by_name(mode)
            self.assertTrue(route.display_label.endswith("（已结束）"))
            self.assertEqual(route.disabled_hint, "活动已结束，暂不可使用")
            self.assertFalse(route.selectable)

            worker = _RecordingWorker()
            c = DesktopController(worker=worker)
            c.toggle(mode, True)
            self.assertEqual(c.selection, [])
            c.apply_session(SessionState(selection=(mode, "arena")))
            self.assertEqual(c.selection, ["arena"])
            c.select_group(route.group)
            self.assertNotIn(mode, c.selection)
            self.assertIn("arena", c.selection)

            # 绕过卡片直接指定执行计划也不能运行过期路线。
            c.selection = [mode, "arena"]
            c.preflight_report = SimpleNamespace(can_start=True)
            c.start()
            self.assertEqual(worker.requests[0].modes, ("arena",))
            self.assertTrue(any("已结束" in notice for notice in worker.notices))

            c.selection = [mode]
            with self.assertRaisesRegex(RuntimeError, "已结束"):
                c.resolve_plan()

    def test_retired_event_is_absent_and_dropped_from_old_sessions(self) -> None:
        """曾保存的旧路线只作未知键清洗，不重新注册或阻塞现役路线。"""
        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        with self.assertRaisesRegex(ValueError, "未知路线"):
            c.toggle("survivor", True)
        c.apply_session(SessionState(selection=("survivor", "arena"),
                                     cycles={"survivor": 3, "arena": 2},
                                     params={"survivor": {}}))
        self.assertEqual(c.selection, ["arena"])
        self.assertNotIn("survivor", c.cycles)
        self.assertNotIn("survivor", c.options)
        c.preflight_report = SimpleNamespace(can_start=True)
        c.start()
        self.assertEqual(worker.requests[0].modes, ("arena",))

    def test_paused_star_is_dropped_from_old_sessions_groups_and_plans(self) -> None:
        """暂缓任务保留卡片，但旧会话、单选、整组和绕过界面的计划都不许启动它。"""
        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        c.apply_session(SessionState(selection=("story_star", "arena")))
        self.assertEqual(c.selection, ["arena"])

        c.toggle("story_star", True)
        self.assertEqual(c.selection, ["arena"])

        group_controller = DesktopController(worker=_RecordingWorker())
        group_controller.select_group(route_by_name("story_star").group)
        self.assertNotIn("story_star", group_controller.selection)

        # 普通主线在两种后端仍能排入计划。
        c.toggle("story", True)
        self.assertIn("story", c.selection)
        c.select_backend("pc")
        self.assertIn("story", dict(c.resolve_plan()[0]))

        c.selection = ["story_star", "arena"]
        c.preflight_report = SimpleNamespace(can_start=True)
        c.start()
        self.assertEqual(worker.requests[0].modes, ("arena",))
        self.assertTrue(any("暂缓" in note for note in worker.notices))
        self.assertFalse(any("已结束" in note for note in worker.notices))

        # 只剩暂缓任务时仍要明确报错，不许静默什么都不跑。
        only = DesktopController(worker=_RecordingWorker())
        only.apply_session(SessionState(selection=("story_star",)))
        self.assertEqual(only.selection, [])
        with self.assertRaises(RuntimeError) as caught:
            only.resolve_plan()
        self.assertIn("至少要勾选一条路线", str(caught.exception))
        only.selection = ["story_star"]
        with self.assertRaises(RuntimeError) as caught:
            only.resolve_plan()
        self.assertIn("暂缓", str(caught.exception))

    def test_fixed_cycle_route_ignores_user_input(self) -> None:
        c = self.controller
        default = route_by_name("world_boss").default_cycles
        c.set_cycles("world_boss", 99)
        self.assertEqual(c.cycles["world_boss"], default)

    def test_cycles_below_minimum_are_rejected(self) -> None:
        # 远征支持编辑次数；固定次数路线直接使用默认值。
        with self.assertRaises(ValueError):
            self.controller.set_cycles("expedition", 0)

    def test_custom_cycle_maximum(self) -> None:
        for mode in ("arena", "expedition", "repeat", "shop_refresh",
                     "penguin_purchase", "craft_equipment"):
            self.controller.set_cycles(mode, 9999)
            self.assertEqual(9999, self.controller.cycles[mode])
            with self.assertRaisesRegex(ValueError, "9999"):
                self.controller.set_cycles(mode, 10000)
        self.controller.set_cycles("shop_refresh", 0)
        self.assertEqual(0, self.controller.cycles["shop_refresh"])
        self.controller.set_cycles("world_boss", 9999)
        self.assertEqual(2, self.controller.cycles["world_boss"])

    def test_pc_launch_uses_explicit_foreground_selection(self) -> None:
        worker = _RecordingWorker()
        controller = DesktopController(worker=worker)
        controller.apply_session(SessionState(
            backend="pc", selection=("arena",), pc_input_mode=PC_INPUT_FOREGROUND,
        ))
        controller.preflight_report = SimpleNamespace(can_start=True)
        controller.start()
        self.assertEqual(worker.requests[0].pc_input_mode, PC_INPUT_FOREGROUND)

    def test_countdown_reminder_defaults_on_and_flows_into_the_request(self) -> None:
        """「游戏提醒」默认开；存档里关掉以后，下一次开跑带的就是关。"""

        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        self.assertTrue(c.countdown_reminder)

        c.apply_session(SessionState(selection=("arena",), countdown_reminder=False))
        self.assertFalse(c.countdown_reminder)

        c.preflight_report = SimpleNamespace(can_start=True)
        c.start()
        self.assertFalse(worker.requests[0].countdown_reminder)

    def test_paused_star_does_not_block_normal_story_on_emulator(self) -> None:
        """新路线只影响它自己：补星暂缓后不可勾选，普通主线必须照常跑。"""
        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        c.toggle("story", True)
        c.toggle("story_star", True)
        c.preflight_report = SimpleNamespace(can_start=True)

        c.start()

        self.assertEqual(c.selection, ["story"])
        self.assertEqual(worker.requests[0].modes, ("story",))
        self.assertEqual(
            dict(worker.requests[0].cycles),
            {"story": route_by_name("story").default_cycles},
        )
        self.assertEqual(worker.notices, [])

    def test_pc_runs_story_and_expedition_in_selection_order(self) -> None:
        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        c.select_backend("pc")
        c.toggle("story", True)
        c.toggle("expedition", True)
        c.preflight_report = SimpleNamespace(can_start=True)

        c.start()

        self.assertEqual(worker.requests[0].modes, ("story", "expedition"))
        self.assertEqual(worker.notices, [])

    def test_pc_cannot_restore_or_select_the_emulator_only_community_route(self) -> None:
        c = self.controller
        c.toggle("arena", True)
        c.toggle("community", True)
        c.select_backend("pc")
        self.assertEqual(c.selection, ["arena"])
        c.toggle("community", True)
        c.select_group(route_by_name("community").group)
        self.assertNotIn("community", c.selection)
        c.apply_session(SessionState(backend="pc", selection=("community", "arena")))
        self.assertEqual(c.plan(), (("arena", route_by_name("arena").default_cycles),))
        c.select_backend("emulator")
        c.toggle("community", True)
        self.assertEqual(c.selection, ["arena", "community"])

    def test_overseas_emulator_blocks_the_cn_only_community_route(self) -> None:
        """模拟器跑外服时，社区签到不可选；残留勾选在执行计划里跳过并说明。"""
        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        c.apply_preflight(SimpleNamespace(can_start=True, emulator_region="overseas"))
        self.assertFalse(c.region_allows("community"))
        self.assertIn("国服", c.route_note("community"))
        c.toggle("community", True)
        self.assertNotIn("community", c.selection)
        c.select_group(route_by_name("community").group)
        self.assertNotIn("community", c.selection)
        c.toggle("arena", True)
        self.assertIn("arena", c.selection)

        # 绕过界面残留的勾选：执行计划跳过并如实说明，其余路线照常跑。
        c.selection = ["community", "arena"]
        c.start()
        self.assertEqual(worker.requests[0].modes, ("arena",))
        self.assertTrue(any("仅国服" in note for note in worker.notices))

        only = DesktopController(worker=_RecordingWorker())
        only.apply_preflight(
            SimpleNamespace(can_start=True, emulator_region="overseas")
        )
        only.selection = ["community"]
        with self.assertRaises(RuntimeError) as caught:
            only.resolve_plan()
        self.assertIn("外服", str(caught.exception))

    def test_cn_or_unknown_region_keeps_the_community_route(self) -> None:
        """国服与未识别区域保持原行为：社区签到照常可选。"""
        for region in ("cn", None):
            c = DesktopController(worker=_RecordingWorker())
            c.apply_preflight(SimpleNamespace(can_start=True, emulator_region=region))
            self.assertTrue(c.region_allows("community"))
            c.toggle("community", True)
            self.assertIn("community", c.selection)

    def test_new_cn_channels_admit_tasks_without_assuming_community_support(self):
        from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

        for channel in ("mi", "bilibili"):
            c = DesktopController(worker=_RecordingWorker())
            c.selection = ["community", "arena"]
            c.apply_preflight(PreflightReport(
                PreflightStatus.PASS, "ok", emulator_package="com.zlongame.cn.epicseven." + channel,
            ))
            self.assertEqual("cn", c.emulator_region)
            self.assertEqual(["arena"], c.selection)
            self.assertIn("渠道", c.route_note("community"))

    def test_unconfirmed_channel_disables_community_only(self):
        c = DesktopController(worker=_RecordingWorker())
        c.selection = ["community", "arena"]
        c.apply_preflight(SimpleNamespace(can_start=True, emulator_region="unknown"))
        self.assertEqual(["arena"], c.selection)
        c.toggle("community", True)
        self.assertNotIn("community", c.selection)

    def test_overseas_preflight_drops_selected_community(self) -> None:
        """检测到外服后，已勾选的社区签到立即从选择里移除。"""
        c = self.controller
        c.toggle("community", True)
        c.toggle("arena", True)
        c.apply_preflight(SimpleNamespace(can_start=True, emulator_region="overseas"))
        self.assertEqual(c.selection, ["arena"])

    def test_empty_selection_still_raises_instead_of_silently_doing_nothing(self) -> None:
        worker = _RecordingWorker()
        c = DesktopController(worker=worker)
        c.toggle("story_star", True)  # 暂缓任务勾不上，等于一条都没选
        c.preflight_report = SimpleNamespace(can_start=True)

        with self.assertRaises(RuntimeError) as caught:
            c.start()

        self.assertIn("至少要勾选一条路线", str(caught.exception))
        self.assertEqual(worker.requests, [])


if __name__ == "__main__":
    unittest.main()


def test_connection_change_invalidates_preflight(tmp_path):
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    controller = DesktopController(worker=_RecordingWorker())
    controller.apply_preflight(PreflightReport(PreflightStatus.PASS, "ok"))
    assert controller.can_start
    controller.set_adb_connection(AdbConnection.manual(str(tmp_path / "adb.exe"), "127.0.0.1:5555"))
    assert controller.preflight_report is None
    assert not controller.can_start


def test_recheck_uses_confirmed_connection(tmp_path):
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    controller = DesktopController(worker=_RecordingWorker())
    confirmed = AdbConnection(str(tmp_path / "adb.exe"), "emulator-5554", expected_package="com.stove.epic7.google")
    controller.apply_preflight(PreflightReport(PreflightStatus.PASS, "ok", adb_connection=confirmed))
    assert controller.recheck_connection() == confirmed
