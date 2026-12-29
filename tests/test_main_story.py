import os
import io
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np
import pytest

from auto_game_unified import main as main_module
from auto_game_unified.core.qqbot import APP_ID_ENV, CLIENT_SECRET_ENV, USER_OPENID_ENV
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import ManualStop, SceneEvidenceUnconfirmed
from auto_game_unified.main import RunResult
from auto_game_unified.games.epic7 import global_popups, relationship_unlock
from auto_game_unified.games.epic7 import modes as modes_module
from auto_game_unified.games.epic7.evidence import shop_refresh as shop_refresh_evidence
from auto_game_unified.games.epic7.modes import get_mode


class _NeverBuiltRunner:
    """假 Runner：被 ``preflight`` 拦下的路线根本不该走到构造它的那一步。"""

    def __init__(self, *_args, **_kwargs):
        raise AssertionError("闸门拦下之后不该再去构造 Runner")


def fake_return_home(*, returns=None, on_call=None):
    """替身 navigator 的 ``return_home``：**必须转发 ``stop_probe``**。

    ``main._enter_mode`` 会核对「接力探针到底被问过没有」——问都没问过就是接线断了，
    直接抛错（见 ``docs/TRANSITION_CONTRACTS.md``「接力契约」卡点②）。所以一个
    不转发 ``stop_probe`` 的替身已经不忠实于 ``Epic7Navigator`` 的接口了：
    它表面上「回大厅成功」，实际上把接力钩子吃掉了。

    转发时给一帧**空白图**：认不出任何页面 ⇒ 探针返回 None ⇒ 走原本的
    「回大厅 → 按路线导航」流程，这些用例关心的东西全都不受影响。代价约 0.2 秒。
    """

    def return_home(**kwargs):
        if on_call is not None:
            on_call()
        probe = kwargs.get("stop_probe")
        if probe is not None:
            probe(np.zeros((1080, 1920, 3), dtype=np.uint8))
        return returns

    return return_home


class MainStoryTests(unittest.TestCase):
    def setUp(self):
        self.token_patch = patch.dict(
            os.environ,
            {APP_ID_ENV: "", CLIENT_SECRET_ENV: "", USER_OPENID_ENV: ""},
            clear=False,
        )
        self.token_patch.start()
        self.addCleanup(self.token_patch.stop)

    def test_live_modes_install_one_global_popup_guard_before_navigation(self):
        # 只验「有导航」的三条：重复刷图 `needs_navigation=False`，根本不建导航器，
        # 它那一档「先装守卫」由下面的 dry-run / 单独用例守住。
        for mode in ("story", "arena", "expedition"):
            with self.subTest(mode=mode):
                runtime = unittest.mock.MagicMock()
                runner_type = unittest.mock.MagicMock()
                runner_type.return_value.run.return_value = 0
                spec = replace(get_mode(mode), runner_type=runner_type)
                events = []
                network_templates = object()
                intimacy_templates = object()
                friendship_templates = object()
                friend_request_templates = object()
                knights_signin_templates = object()
                gift_support_templates = object()
                knights_weekly_reward_templates = object()
                pet_gift_templates = object()
                web_network_error_templates = object()
                worldboss_support_reward_templates = object()
                # 「段位升级奖励」弹窗（2026-10-20 接，第 11 个全局弹窗）。
                arena_rank_reward_templates = object()
                smith_upgrade_templates = object()
                # 「战斗记录」弹窗（2026-10-30 接，第 12 个全局弹窗）。
                battle_record_templates = object()
                # 「新的每周排名开始！」（2026-11-09 接，第 24 类）。
                weekly_rank_start_templates = object()
                # 「每周排名选择奖励」（2026-11-09 接，第 25 类）：
                # 紧跟在上一类之后，要选奖励再领取，点一下关不掉。
                weekly_rank_select_templates = object()
                # 「骑士团成长Rank提升」弹窗（2026-10-30 接，第 13 个）。
                knights_growth_rank_templates = object()
                # 「支线故事通知」弹窗（2026-11-01 接，第 14 个）。
                side_story_notice_templates = object()
                # 「获得奖励」通知（2026-11-01 接，第 15 个）。
                reward_notice_templates = object()
                # 「领取支援物品」（2026-11-02 接，第 16 类）。
                gift_claim_templates = object()
                # 「账号 Rank 提升」（2026-11-02 接，第 17 类）。
                account_rank_up_templates = object()
                # 「账号升等」（2026-11-22 接）：与上面那条不是同一个弹窗，
                # 标题「升级!」+「账号升等，行动力上限已提升。」+ 两组数字。
                account_level_up_templates = object()
                # 「变更日期」「获得登录奖励」（2026-11-03 接，第 18/19 类）：
                # 游戏按时间自己弹的两条，主线 18:00 那次超时与 18:01 那次回首页失败
                # 分别是它们。
                date_change_templates = object()
                # 2026-11-29：队伍页点「开始战斗」后新增的确认弹窗（第 27 类）。
                # 归守卫而不是某条路线的一页 —— 所有战斗路线当天第一次开打都会撞上。
                battle_start_confirm_templates = object()
                login_reward_templates = object()
                # 2026-11-05/06 接的两类（第 20/21 类）：
                #   「骑士团活动」整屏页 —— PC 上 ESC 关不掉 ⇒ 回首页失败 ⇒ 整链中止。
                #     注意它虽然挂在守卫的 kwargs 里，但 `_find_popup` 里**不注册**
                #     （骑士团捐赠正常流程会进那页，注册会被踢出去）；实际用它的是
                #     `home_return` 的 ⑦.5。这里只是构造参数，别以为它在这里生效。
                #   「无法控制」剧情弹窗 —— 标准居中模态框，放守卫里安全。
                knights_activity_templates = object()
                uncontrollable_templates = object()
                # 2026-11-06 第 22 类：「轻触后解锁」教学遮罩（吞点击也吞 ESC）。
                tutorial_unlock_templates = object()
                # 2026-11-06 第 23 类：新手账号大厅右上角「跳过教学 ✕」（顶掉快捷菜单）。
                tutorial_skip_templates = object()
                # 2026-11-17 第 24 类：「装备背包已满」（模拟器缺图 ⇒ 这里用哨兵对象）。
                equipment_bag_full_templates = object()
                # ⚠️ 本文件三处 B023 抑制标记都是误报：events 虽然在外层循环里被重新赋值，
                # 但这些 side_effect / on_call 都是**当轮同步调用**的（mock 在被调用的那一刻
                # 就执行它），取不到下一轮的值。ruff 只看语法，看不出调用时机。
                runtime.set_capture_guard.side_effect = lambda guard: (
                    events.append("guard")  # noqa: B023
                )

                # ⚠️ 用 ExitStack 拍平：CPython 对静态嵌套块有 20 层上限，
                # `with a, b, c...` 的每个 item 都会编译成一层嵌套；弹窗 loader
                # 加满后整个文件连 py_compile 都过不了（2026-11-06）。
                # 以后每接一类弹窗只需加一条 enter_context，不必再数层数。
                # ⚠️ 每个 patch 与下面写死的 kwargs 断言必须同进同出：少一个，
                # 加载期就会真的去读模板目录，在没模板的环境里直接报错。
                with ExitStack() as stack:
                    stack.enter_context(
                        patch.object(main_module, "_build_runtime", return_value=runtime)
                    )
                    guard_type = stack.enter_context(
                        patch.object(global_popups, "Epic7GlobalPopupGuard")
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_network_reconnect_templates",
                            return_value=network_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(global_popups, "load_smith_upgrade_templates", return_value=smith_upgrade_templates)
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_intimacy_level_up_templates",
                            return_value=intimacy_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_friendship_points_templates",
                            return_value=friendship_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_friend_request_templates",
                            return_value=friend_request_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_knights_signin_templates",
                            return_value=knights_signin_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_knights_weekly_reward_templates",
                            return_value=knights_weekly_reward_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_gift_support_templates",
                            return_value=gift_support_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_pet_gift_templates",
                            return_value=pet_gift_templates,
                        )
                    )
                    stack.enter_context(
                        # 网页「网络错误」长条（2026-10-07 接，第 9 个全局弹窗）。
                        # ⚠️ 这个 patch 与被写死的 kwargs 断言**必须同进同出** ——
                        # 少一个，加载期就会真的去读模板目录，在没模板的环境里直接报错。
                        patch.object(
                            global_popups,
                            "load_web_network_error_templates",
                            return_value=web_network_error_templates,
                        )
                    )
                    stack.enter_context(
                        # 「变更日期」「获得登录奖励」（2026-11-03 接，第 18/19 类）。
                        # 同一条规矩：patch 与写死的 kwargs 断言必须同进同出。
                        patch.object(
                            global_popups,
                            "load_date_change_templates",
                            return_value=date_change_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_battle_start_confirm_templates",
                            return_value=battle_start_confirm_templates,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            global_popups,
                            "load_login_reward_templates",
                            return_value=login_reward_templates,
                        )
                    )
                    stack.enter_context(
                        # 「世界首领辅助队伍奖励」弹窗（2026-10-19 接，第 10 个全局弹窗）。
                        # 同一条规矩：这个 patch 与被写死的 kwargs 断言必须同进同出。
                        patch.object(
                            global_popups,
                            "load_worldboss_support_reward_templates",
                            return_value=worldboss_support_reward_templates,
                        )
                    )
                    stack.enter_context(
                        # 「段位升级奖励」弹窗：只在首次升至某段位时出现一次，
                        # 2026-10-20 08:02 那次竞技场 ✗ 就是它（上面那条规矩同样适用）。
                        patch.object(
                            global_popups,
                            "load_arena_rank_reward_templates",
                            return_value=arena_rank_reward_templates,
                        )
                    )
                    stack.enter_context(
                        # 「战斗记录」弹窗：进竞技场时就弹的防守战报，2026-10-30 接。
                        patch.object(
                            global_popups,
                            "load_battle_record_templates",
                            return_value=battle_record_templates,
                        )
                    )
                    stack.enter_context(
                        # 「新的每周排名开始！」：每周一结算后进竞技场时的一次性通知。
                        patch.object(
                            global_popups,
                            "load_weekly_rank_start_templates",
                            return_value=weekly_rank_start_templates,
                        )
                    )
                    stack.enter_context(
                        # 「每周排名选择奖励」：接在通知层之后，要选钻石再领取。
                        patch.object(
                            global_popups,
                            "load_weekly_rank_select_templates",
                            return_value=weekly_rank_select_templates,
                        )
                    )
                    stack.enter_context(
                        # 「骑士团成长Rank提升」弹窗：只在骑士团成长等级提升时出现。
                        # 这一组沿用历史的 patch.multiple（合成一个上下文管理器）；
                        # 外层已用 ExitStack 拍平，不必再靠合并来省嵌套层数。
                        patch.multiple(
                            global_popups,
                            load_knights_growth_rank_templates=unittest.mock.MagicMock(
                                return_value=knights_growth_rank_templates
                            ),
                            load_side_story_notice_templates=unittest.mock.MagicMock(
                                return_value=side_story_notice_templates
                            ),
                            load_reward_notice_templates=unittest.mock.MagicMock(
                                return_value=reward_notice_templates
                            ),
                            load_gift_claim_templates=unittest.mock.MagicMock(
                                return_value=gift_claim_templates
                            ),
                            load_account_rank_up_templates=unittest.mock.MagicMock(
                                return_value=account_rank_up_templates
                            ),
                            load_account_level_up_templates=unittest.mock.MagicMock(
                                return_value=account_level_up_templates
                            ),
                            # 2026-11-05/06 第 20/21 类。
                            load_knights_activity_templates=unittest.mock.MagicMock(
                                return_value=knights_activity_templates
                            ),
                            load_uncontrollable_templates=unittest.mock.MagicMock(
                                return_value=uncontrollable_templates
                            ),
                            # 2026-11-06 第 22 类。
                            load_tutorial_unlock_templates=unittest.mock.MagicMock(
                                return_value=tutorial_unlock_templates
                            ),
                            # 2026-11-06 第 23 类。
                            load_tutorial_skip_templates=unittest.mock.MagicMock(
                                return_value=tutorial_skip_templates
                            ),
                            # 2026-11-17 第 24 类。
                            load_equipment_bag_full_templates=unittest.mock.MagicMock(
                                return_value=equipment_bag_full_templates
                            ),
                        )
                    )
                    install_extension = stack.enter_context(patch.object(
                        relationship_unlock, "install_relationship_unlock_popup",
                        side_effect=lambda guard, _root: guard,
                    ))
                    navigator_type = stack.enter_context(
                        patch.object(main_module, "Epic7Navigator")
                    )
                    home_return_type = stack.enter_context(
                        patch.object(main_module, "HomeReturn")
                    )
                    # 竞技场/主线/远征会带 stop_probe（接力观察窗）进来，狗粮不带；
                    # 两条路径都必须发生在弹窗守卫装好之后，所以这里二者都接受。
                    # 带 stop_probe 时替身必须转发它，否则 `_enter_mode` 会判定接线断了。
                    #
                    # ⚠️ 2026-09-25：竞技场切到「回大厅」新流程（v2）之后，这里替换的
                    # 对象从 `navigator.return_home` 改成了 `main.HomeReturn` ——
                    # 白名单路线走 v2、压根不碰导航器那个方法，再替换它记不到事件。
                    navigator_type.return_value.return_home.side_effect = (
                        fake_return_home(
                            on_call=lambda: events.append("navigation")  # noqa: B023
                        )
                    )
                    home_return_type.return_value.side_effect = (
                        fake_return_home(
                            on_call=lambda: events.append("navigation")  # noqa: B023
                        )
                    )
                    main_module.run_mode(
                        spec=spec,
                        dry_run=False,
                        max_cycles=1,
                        start_state=spec.default_state,
                    )

                runtime.set_capture_guard.assert_called_once_with(
                    guard_type.return_value
                )
                guard_type.assert_called_once_with(
                    network_templates,
                    smith_upgrade_templates=smith_upgrade_templates,
                    intimacy_templates=intimacy_templates,
                    friendship_templates=friendship_templates,
                    friend_request_templates=friend_request_templates,
                    knights_signin_templates=knights_signin_templates,
                    gift_support_templates=gift_support_templates,
                    knights_weekly_reward_templates=knights_weekly_reward_templates,
                    pet_gift_templates=pet_gift_templates,
                    web_network_error_templates=web_network_error_templates,
                    date_change_templates=date_change_templates,
                    battle_start_confirm_templates=battle_start_confirm_templates,
                    login_reward_templates=login_reward_templates,
                    worldboss_support_reward_templates=(
                        worldboss_support_reward_templates
                    ),
                    arena_rank_reward_templates=arena_rank_reward_templates,
                    battle_record_templates=battle_record_templates,
                    weekly_rank_start_templates=weekly_rank_start_templates,
                    weekly_rank_select_templates=weekly_rank_select_templates,
                    # 「每周排名选择奖励」选哪一张：默认钻石（2026-11-16 做成选项）。
                    weekly_reward="diamond",
                    knights_growth_rank_templates=knights_growth_rank_templates,
                    side_story_notice_templates=side_story_notice_templates,
                    reward_notice_templates=reward_notice_templates,
                    gift_claim_templates=gift_claim_templates,
                    account_rank_up_templates=account_rank_up_templates,
                    account_level_up_templates=account_level_up_templates,
                    # 2026-11-05/06 第 20/21 类，与上面 patch.multiple 同进同出。
                    knights_activity_templates=knights_activity_templates,
                    uncontrollable_templates=uncontrollable_templates,
                    tutorial_unlock_templates=tutorial_unlock_templates,
                    tutorial_skip_templates=tutorial_skip_templates,
                    equipment_bag_full_templates=equipment_bag_full_templates,
                )
                install_extension.assert_called_once()
                self.assertIs(install_extension.call_args.args[0], guard_type.return_value)
                self.assertEqual("global", install_extension.call_args.args[1].name)
                self.assertEqual(["guard", "navigation"], events)

    def test_dry_run_does_not_install_global_popup_guard(self):
        runtime = unittest.mock.MagicMock()
        runner_type = unittest.mock.MagicMock()
        runner_type.return_value.run.return_value = 0
        spec = replace(get_mode("story"), runner_type=runner_type)

        with (
            patch.object(main_module, "_build_runtime", return_value=runtime),
            patch.object(main_module, "build_route_popup_guard") as guard_type,
        ):
            main_module.run_mode(
                spec=spec,
                dry_run=True,
                max_cycles=1,
                start_state=spec.default_state,
            )

        runtime.set_capture_guard.assert_not_called()
        guard_type.assert_not_called()

    def test_live_run_passes_one_recovery_gate_to_the_runner(self):
        runtime = unittest.mock.MagicMock()
        runner_type = unittest.mock.MagicMock()
        runner_type.return_value.run.return_value = 0
        spec = replace(get_mode("story"), runner_type=runner_type)

        with (
            patch.object(main_module, "_build_runtime", return_value=runtime),
            patch.object(main_module, "Epic7Navigator") as navigator_type,
        ):
            navigator_type.return_value.return_home.side_effect = fake_return_home()
            main_module.run_mode(
                spec=spec,
                dry_run=False,
                max_cycles=1,
                start_state="stage",
            )

        options = runner_type.call_args.kwargs
        self.assertIsInstance(options["recovery_gate"], RecoveryGate)
        # ⚠️ 只给闸门，**不给**任何「恢复」回调：那条通道 2026-09-26 整段删除
        # （用户拍板「回家就是结束」）。谁把它加回来，这里立刻红。
        self.assertNotIn("recovery", options)

    def test_runtime_routes_only_campfire_wake_to_the_window_wake_channel(self):
        window = unittest.mock.MagicMock()
        with patch.object(main_module, "Epic7Window", return_value=window):
            runtime = main_module._build_runtime("expedition", dry_run=False)

        window.capture_content.return_value = np.zeros((1080, 1920, 3), dtype=np.uint8)
        runtime.capture()
        runtime.click((1000, 548), "wake-campfire-ui")
        runtime.click((1062, 993), "public-recruit")

        window.wake_content.assert_called_once_with((1000, 548))
        window.click_content.assert_called_once_with((1062, 993))
        window.wake.assert_not_called()
        window.click.assert_not_called()

    def test_runtime_checks_the_emulator_input_channel_only_when_live(self):
        """干跑不点击，不该去动 adb 服务；实跑必须先自检一次通道。

        背景：模拟器重启后 host 侧 adb server 常还挂在旧连接上（设备 offline），
        表现是「画面看得见、点不动」，上层只看到「点击验收无效」。
        2026-09-24 / 2026-09-28 各实机踩过一次。
        """
        dry_window = unittest.mock.MagicMock()
        with patch.object(main_module, "Epic7Window", return_value=dry_window):
            main_module._build_runtime("story", dry_run=True)
        dry_window.ensure_input_channel.assert_not_called()

        live_window = unittest.mock.MagicMock()
        with patch.object(main_module, "Epic7Window", return_value=live_window):
            main_module._build_runtime("story", dry_run=False)
        live_window.ensure_input_channel.assert_called_once_with()

    def test_emulator_runtime_routes_swipe_to_the_ldplayer_channel(self):
        window = unittest.mock.MagicMock()
        with patch.object(main_module, "Epic7Window", return_value=window):
            runtime = main_module._build_runtime("shop_refresh", dry_run=False)

        window.capture_content.return_value = np.zeros((1080, 1920, 3), dtype=np.uint8)
        runtime.capture()
        runtime.swipe((1300, 798), (1300, 168), 500, "shop-scroll-bottom")

        window.swipe_content.assert_called_once_with((1300, 798), (1300, 168), 500)
        window.swipe.assert_not_called()

    def test_shop_refresh_live_is_blocked_before_runtime_until_current_evidence_exists(self):
        # ⚠️ 打到 ``evidence.shop_refresh`` 的模块属性上，不是 ``main_module`` 上：
        # 这条闸门 2026-09-27 起由 ``modes._preflight_shop_refresh`` 在**调用时**读那个
        # 模块属性（路线级钩子，见 ``modes.ModeSpec.preflight``）。以前它读的是
        # ``main`` 里 import 的那份名字，所以打到 ``main_module`` 上；现在打那边不再生效。
        with (
            patch.object(shop_refresh_evidence, "LIVE_TRANSACTIONS_VERIFIED", False),
            patch.object(main_module, "_build_runtime") as build_runtime,
        ):
            with self.assertRaisesRegex(RuntimeError, "当前客户端实证"):
                main_module.run_mode(
                    spec=get_mode("shop_refresh"),
                    dry_run=False,
                    max_cycles=1,
                    start_state="scan_top",
                    window_backend="emulator",
                )

        build_runtime.assert_not_called()

    def test_the_preflight_hook_stops_the_route_before_any_runtime_exists(self):
        """通用接线：``run_mode`` 认的是「注册项上有没有钩子」，不认具名路线。

        ⚠️ 为什么要单独钉一条：钩子写进注册项、却忘了在 ``run_mode`` 里取用，
        **一点症状都没有** —— 路线照跑，只是闸门不生效。上面那条刷书签的用例
        只能证明「这条路线被拦住了」，证明不了「拦它的是钩子机制」。
        """
        spec = modes_module.ModeSpec(
            name="fake_hook_route",
            label="假路线",
            default_state="x",
            states=frozenset({"x"}),
            build_machine=lambda *_a, **_k: None,
            runner_type=_NeverBuiltRunner,
            preflight=lambda mode, dry_run: f"闸门拦下了 {mode}",
        )

        with patch.object(main_module, "_build_runtime") as build_runtime:
            with self.assertRaisesRegex(RuntimeError, "闸门拦下了 fake_hook_route"):
                main_module.run_mode(
                    spec=spec,
                    dry_run=False,
                    max_cycles=1,
                    start_state="x",
                    window_backend="emulator",
                )

        # 闸门必须在建 runtime **之前**生效（拦下的路线不该先开个窗口）。
        build_runtime.assert_not_called()

    def test_the_runner_options_hook_reaches_the_runner_constructor(self):
        """通用接线：``runner_options`` 的返回值要合进 Runner 的构造参数。

        竞技场的两个落盘位置就是从 ``if spec.name == "arena"`` 挪到这条钩子上的；
        钩子不生效的症状是「不落盘」，只在需要复盘胜负时才看得出来。
        """
        seen: dict = {}

        class _SpyRunner:
            def __init__(self, machine, runtime, **options):
                seen.update(options)

            def run(self, max_cycles=None):
                seen["cycles"] = max_cycles
                return 1

        spec = modes_module.ModeSpec(
            name="fake_hook_route",
            label="假路线",
            default_state="x",
            states=frozenset({"x"}),
            build_machine=lambda *_a, **_k: object(),
            runner_type=_SpyRunner,
            # 钩子拿到的必须是**主线的运行时产物根**，不是 modes 自己猜的一个。
            # 源码运行时它就是包目录；打包安装后是 %LOCALAPPDATA%\ArkyAssistant
            # （账号目录 ``accounts/`` 就落在它下面）。
            runner_options=lambda root, dry_run, params: {
                "收到的根": root,
                "干跑": dry_run,
                # 第三个入参是界面传来的路线参数（2026-10-22 开的通道）。
                "收到的参数": params,
            },
        )

        with (
            patch.object(main_module, "_build_runtime"),
            patch.object(main_module, "_install_finish_home"),
        ):
            result = main_module.run_mode(
                spec=spec,
                dry_run=True,
                max_cycles=1,
                start_state="x",
                window_backend="emulator",
                params={"打不打NPC": True},
            )

        self.assertEqual(main_module.DATA_ROOT, seen["收到的根"])
        self.assertIs(True, seen["干跑"])
        # 参数原样到钩子手里，主入口不解释内容。
        self.assertEqual({"打不打NPC": True}, seen["收到的参数"])
        # recovery_gate 由 run_mode 自己给，不该被路线钩子挤掉。
        self.assertIn("recovery_gate", seen)
        self.assertEqual(1, seen["cycles"])
        self.assertEqual(1, result.completed_cycles)

    def test_pc_runtime_calibrates_window_and_logs_actual_geometry(self):
        window = unittest.mock.MagicMock()
        window.ensure_render_size.return_value = unittest.mock.MagicMock(
            before=unittest.mock.MagicMock(width=1280, height=720),
            after=unittest.mock.MagicMock(width=1920, height=1080),
            adjusted=True,
        )
        output = io.StringIO()
        with (
            patch.object(main_module, "Epic7PcWindow", return_value=window),
            redirect_stdout(output),
        ):
            runtime = main_module._build_runtime(
                "story", dry_run=True, window_backend="pc"
            )

        window.ensure_render_size.assert_called_once_with()
        window.set_event_sink.assert_called_once_with(runtime.log)
        self.assertIn("调整前=1280x720", output.getvalue())
        self.assertIn("调整后=1920x1080", output.getvalue())
        # 文案 2026-09-28 改过：PC 现在可以往 templates/<路线>/pc/ 放专属图，
        # 不再是「一律用共享模拟器模板」。
        self.assertIn(
            "模板来源=templates", output.getvalue()
        )

    def test_pc_run_uses_shared_template_root(self):
        runtime = unittest.mock.MagicMock()
        machine = object()
        build_machine = unittest.mock.MagicMock(return_value=machine)
        runner_type = unittest.mock.MagicMock()
        runner_type.return_value.run.return_value = 0
        spec = replace(
            get_mode("story"),
            build_machine=build_machine,
            runner_type=runner_type,
        )
        with patch.object(main_module, "_build_runtime", return_value=runtime):
            main_module.run_mode(
                spec=spec,
                dry_run=True,
                max_cycles=1,
                start_state=spec.default_state,
                window_backend="pc",
            )

        build_machine.assert_called_once()
        template_root = build_machine.call_args.args[0]
        self.assertEqual("templates", template_root.name)
        # 平台差异只在「模板根」这一个对象里：跑 PC 时它会自动去
        # ``templates/**/pc/`` 找专属图，找不到就退回模拟器图。工厂不再收平台参数。
        self.assertEqual("pc", template_root.backend)

    def test_parser_accepts_internal_stop_file(self):
        args = main_module.parse_args(["--stop-file", r"D:\temp\stop.signal"])

        self.assertEqual(r"D:\temp\stop.signal", args.stop_file)

    def test_build_runtime_stops_when_gui_stop_file_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            stop_file = Path(directory) / "stop.signal"
            stop_file.touch()
            window = unittest.mock.MagicMock()
            with patch.object(main_module, "Epic7Window", return_value=window):
                runtime = main_module._build_runtime(
                    "story", dry_run=False, stop_file=stop_file
                )

            with self.assertRaises(ManualStop):
                runtime.capture()
            window.capture_content.assert_not_called()
            window.capture.assert_not_called()

    def test_live_run_returns_home_and_navigates_before_runner(self):
        runtime = unittest.mock.MagicMock()
        lobby = object()
        with (
            patch.object(main_module, "_build_runtime", return_value=runtime),
            patch.object(main_module, "Epic7Navigator") as navigator_type,
            patch("auto_game_unified.games.epic7.story.StoryRunner.run", return_value=1),
        ):
            navigator_type.return_value.return_home.side_effect = fake_return_home(
                returns=lobby
            )
            result = main_module.run_mode(
                spec=get_mode("story"), dry_run=False, max_cycles=1, start_state="stage"
            )

        self.assertEqual(1, result.completed_cycles)
        # 主线带接力探针：回大厅时每确认一帧稳定画面就问一次探针，所以必须传 stop_probe。
        navigator_type.return_value.return_home.assert_called_once()
        self.assertTrue(
            callable(
                navigator_type.return_value.return_home.call_args.kwargs["stop_probe"]
            )
        )
        navigator_type.return_value.navigate.assert_called_once_with("story", lobby_screen=lobby)

    def test_story_mode_dispatches_to_story_runner(self):
        with patch.object(main_module, "run_mode", return_value=RunResult(0)) as run_story:
            exit_code = main_module.main(["--mode", "story", "--max-cycles", "2"])

        call = run_story.call_args
        self.assertEqual(0, exit_code)
        self.assertEqual("story", call.kwargs["spec"].name)
        self.assertEqual(True, call.kwargs["dry_run"])
        self.assertEqual(2, call.kwargs["max_cycles"])
        self.assertEqual("stage", call.kwargs["start_state"])

    def test_repeat_mode_dispatches_to_repeat_runner(self):
        with patch.object(main_module, "run_mode", return_value=RunResult(0)) as run_repeat:
            exit_code = main_module.main(["--mode", "repeat", "--max-cycles", "2"])

        call = run_repeat.call_args
        self.assertEqual(0, exit_code)
        self.assertEqual("repeat", call.kwargs["spec"].name)
        self.assertTrue(call.kwargs["dry_run"])
        self.assertEqual(2, call.kwargs["max_cycles"])
        self.assertEqual("team", call.kwargs["start_state"])

    def test_world_boss_defaults_to_two_cycles_without_the_flag(self):
        """世界首领战每天固定 2 次：不给 --max-cycles 也能跑，而不是报错。"""
        with patch.object(
            main_module, "run_mode", return_value=RunResult(0)
        ) as run_world_boss:
            exit_code = main_module.main(["--mode", "world_boss"])

        call = run_world_boss.call_args
        self.assertEqual(0, exit_code)
        self.assertEqual("world_boss", call.kwargs["spec"].name)
        self.assertTrue(call.kwargs["dry_run"])
        self.assertEqual(2, call.kwargs["max_cycles"])

    def test_expedition_has_no_difficulty_command_line_option(self):
        with self.assertRaises(SystemExit):
            main_module.parse_args(
                ["--mode", "expedition", "--difficulty", "2"]
            )

    def test_expedition_parser_does_not_expose_a_difficulty_value(self):
        args = main_module.parse_args(["--mode", "expedition"])

        self.assertFalse(hasattr(args, "difficulty"))

    def test_story_rejects_an_arena_resume_state(self):
        with self.assertRaisesRegex(SystemExit, "不适用于模式 story"):
            main_module.main(["--mode", "story", "--start-state", "list"])

    def test_live_run_requires_a_positive_cycle_limit(self):
        # ⚠️ 样例不能再用主线：2026-11-29 起主线次数固定为「自动执行」，
        # 不传 --max-cycles 也会自动填满，这一条就再也拦不到东西了。用远征。
        for arguments in (
            ["--mode", "expedition", "--live", "--confirm", "RUN"],
            ["--mode", "expedition", "--live", "--confirm", "RUN", "--max-cycles", "0"],
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaisesRegex(SystemExit, "--max-cycles 为正数"):
                    main_module.main(arguments)

    def test_live_run_rejects_above_custom_cycle_limit(self):
        with self.assertRaisesRegex(SystemExit, "9999"):
            main_module.main(["--mode", "shop_refresh", "--live", "--confirm", "RUN",
                              "--max-cycles", "10000"])

    def test_live_run_rejects_manual_start_state(self):
        with self.assertRaisesRegex(SystemExit, "空跑诊断模式"):
            main_module.main(
                [
                    "--mode",
                    "story",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "1",
                    "--start-state",
                    "active",
                ]
            )

    def test_resource_stop_returns_exit_code_two(self):
        with patch.object(main_module, "run_mode", return_value=RunResult(3, resource_exhausted=True)):
            exit_code = main_module.main(
                ["--mode", "story", "--live", "--confirm", "RUN", "--max-cycles", "5"]
            )

        self.assertEqual(2, exit_code)

    def test_live_closeout_warning_preserves_business_exit_code(self):
        for exhausted, expected in ((False, 0), (True, 2)):
            with (
                self.subTest(exhausted=exhausted),
                patch.object(main_module, "run_mode", return_value=RunResult(
                    1, resource_exhausted=exhausted, closeout_warning="回大厅超时"
                )),
                patch.object(main_module, "_notify_live"),
                patch("builtins.print") as output,
            ):
                exit_code = main_module.main(
                    ["--mode", "story", "--live", "--confirm", "RUN", "--max-cycles", "1"]
                )
                self.assertEqual(expected, exit_code)
                output.assert_any_call("收尾待确认 模式=story 原因=回大厅超时", flush=True)

    def test_runtime_failure_returns_exit_code_one(self):
        with patch.object(main_module, "run_mode", side_effect=RuntimeError("unknown page")):
            exit_code = main_module.main(
                ["--mode", "story", "--live", "--confirm", "RUN", "--max-cycles", "1"]
            )

        self.assertEqual(1, exit_code)

    def test_manual_p_stop_returns_exit_code_130(self):
        with patch.object(main_module, "run_mode", side_effect=ManualStop("P")):
            exit_code = main_module.main(
                ["--mode", "story", "--live", "--confirm", "RUN", "--max-cycles", "1"]
            )

        self.assertEqual(130, exit_code)

    def test_live_success_sends_one_completion_notification(self):
        with (
            patch.object(main_module, "run_mode", return_value=RunResult(2)),
            patch.object(main_module, "send_qqbot_c2c") as send,
            patch.object(main_module.time, "monotonic", side_effect=[100.0, 165.0]),
        ):
            exit_code = main_module.main(
                [
                    "--mode",
                    "story",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "2",
                ]
            )

        self.assertEqual(0, exit_code)
        title, content = send.call_args.args
        self.assertIn("主线运行结果", title)
        self.assertIn("• 主线\n完成 · 2 关", content)
        self.assertIn("总用时 1分05秒", content)
        send.assert_called_once_with(title, content)

    def test_live_resource_stop_sends_one_resource_notification(self):
        with (
            patch.object(
                main_module,
                "run_mode",
                return_value=RunResult(3, resource_exhausted=True),
            ),
            patch.object(main_module, "send_qqbot_c2c") as send,
        ):
            exit_code = main_module.main(
                [
                    "--mode",
                    "story",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "5",
                ]
            )

        self.assertEqual(2, exit_code)
        title, content = send.call_args.args
        self.assertIn("未完成", content)
        self.assertIn("• 主线\n未完成 · 3/5 关", content)
        send.assert_called_once_with(title, content)

    def test_live_natural_end_sends_completion_notification_but_keeps_exit_two(self):
        """今日次数/内容到底：通知写「已完成」，底层退出码仍按协议保留 2。"""

        with (
            patch.object(
                main_module,
                "run_mode",
                return_value=RunResult(
                    2, resource_exhausted=True, natural_end=True
                ),
            ),
            patch.object(main_module, "send_qqbot_c2c") as send,
        ):
            exit_code = main_module.main(
                [
                    "--mode",
                    "story",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "2",
                ]
            )

        self.assertEqual(2, exit_code)
        title, content = send.call_args.args
        self.assertIn("主线运行结果", title)
        self.assertNotIn("资源不足", title)
        self.assertIn("• 主线\n完成 · 2 关", content)
        send.assert_called_once_with(title, content)

    def test_live_runtime_failure_sends_one_failure_notification(self):
        with (
            patch.object(
                main_module, "run_mode", side_effect=RuntimeError("等待动作[enter_shop]目标画面超时")
            ),
            patch.object(main_module, "send_qqbot_c2c") as send,
        ):
            exit_code = main_module.main(
                [
                    "--mode",
                    "arena",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "1",
                ]
            )

        self.assertEqual(1, exit_code)
        title, content = send.call_args.args
        self.assertIn("竞技场运行结果", title)
        self.assertIn("• 竞技场\n失败", content)
        self.assertIn("操作后未确认进入预期页面", content)
        self.assertNotIn("enter_shop", content)
        self.assertNotIn("runtime_diagnostics", content)
        # 跑挂了要推到 QQ：这正是「有问题就报错」那条路径。
        send.assert_called_once_with(title, content)

    def test_unexpected_live_exception_notifies_then_preserves_exception(self):
        with (
            patch.object(main_module, "run_mode", side_effect=ValueError("bad state")),
            patch.object(main_module, "send_qqbot_c2c") as send,
            self.assertRaisesRegex(ValueError, "bad state"),
        ):
            main_module.main(
                [
                    "--mode",
                    "repeat",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "1",
                ]
            )

        send.assert_called_once()

    def test_manual_stop_does_not_notify(self):
        with (
            patch.object(main_module, "run_mode", side_effect=ManualStop("P")),
            patch.object(main_module, "send_qqbot_c2c") as send,
        ):
            exit_code = main_module.main(
                [
                    "--mode",
                    "story",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "1",
                ]
            )

        self.assertEqual(130, exit_code)
        send.assert_not_called()

    def test_dry_run_does_not_notify(self):
        with (
            patch.object(main_module, "run_mode", return_value=RunResult(1)),
            patch.object(main_module, "send_qqbot_c2c") as send,
        ):
            exit_code = main_module.main(
                ["--mode", "story", "--max-cycles", "1"]
            )

        self.assertEqual(0, exit_code)
        send.assert_not_called()

    def test_notification_bug_does_not_change_success_exit_code(self):
        with (
            patch.object(main_module, "run_mode", return_value=RunResult(1)),
            patch.object(
                main_module,
                "send_qqbot_c2c",
                side_effect=RuntimeError("notify bug"),
            ),
        ):
            exit_code = main_module.main(
                [
                    "--mode",
                    "expedition",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--max-cycles",
                    "1",
                ]
            )

        self.assertEqual(0, exit_code)


def test_cli_entry_publishes_session_zip_and_restores_environment(tmp_path, monkeypatch):
    import json
    import os
    from zipfile import ZipFile
    from auto_game_unified import main as main_module
    from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV

    monkeypatch.delenv(FAILURE_WINDOW_ENV, raising=False)
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    def fake_main(argv):
        first = Path(os.environ[FAILURE_WINDOW_ENV])
        with ZipFile(first, "w") as archive:
            archive.writestr("incident.json", json.dumps({
                "route": "story", "error": "timeout", "evidence_dir": "",
            }))
            archive.writestr("frames/01_frame.png", b"frame")
        return 1
    monkeypatch.setattr(main_module, "main", fake_main)
    assert main_module.cli_entry(["--mode", "story"]) == 1
    assert FAILURE_WINDOW_ENV not in os.environ
    reports = list((tmp_path / "reports").glob("E7-*.zip"))
    assert len(reports) == 1
    with ZipFile(reports[0]) as archive:
        assert any(name.endswith("/frames/01_frame.png") for name in archive.namelist())
    assert not list(tmp_path.rglob("*.png"))


if __name__ == "__main__":
    unittest.main()


def test_cli_session_failure_does_not_enable_legacy_image_writes(tmp_path, monkeypatch):
    import os
    from auto_game_unified import main as main_module
    from auto_game_unified.core.failure_history import DISABLED_SESSION, FAILURE_WINDOW_ENV
    from auto_game_unified.core.runtime import Runtime

    monkeypatch.delenv(FAILURE_WINDOW_ENV, raising=False)
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    def fail(*args):
        raise OSError("no storage")
    monkeypatch.setattr(main_module, "create_session", fail)
    def fake_main(argv):
        assert os.environ[FAILURE_WINDOW_ENV] == DISABLED_SESSION
        screen = np.zeros((3, 4, 3), dtype=np.uint8)
        runtime = Runtime(lambda: screen, lambda _: None, diagnostic_dir=tmp_path / "epic7_story")
        runtime.save_diagnostic("test", screen)
        runtime.save_current_frame(screen)
        runtime.record_failure(RuntimeError("failure"))
        return 1
    monkeypatch.setattr(main_module, "main", fake_main)
    assert main_module.cli_entry(["--mode", "story"]) == 1
    assert not list(tmp_path.rglob("*.png"))
    assert not list(tmp_path.rglob("*.zip"))
    assert FAILURE_WINDOW_ENV not in os.environ


@pytest.mark.parametrize(("backend", "factory"), [("pc", "Epic7PcWindow"), ("emulator", "Epic7Window")])
def test_default_runtime_capture_reads_physical_frame_once_before_original_guard(monkeypatch, tmp_path, backend, factory):
    window = unittest.mock.MagicMock()
    physical = np.full((1080, 1920, 3), 20, dtype=np.uint8)
    physical[0, 0] = (1, 2, 3)
    physical[-1, -1] = (4, 5, 6)
    physical.flags.writeable = False
    window.capture_content.return_value = physical
    window.capture.side_effect = AssertionError("default route backend must acquire physical pixels")
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, factory, lambda: window)
    runtime = main_module._build_runtime("story", dry_run=False, window_backend=backend)

    def guard(calling_runtime, frame):
        assert calling_runtime is runtime
        assert frame.shape == (1080, 1920, 3)
        np.testing.assert_array_equal(frame, physical)
        return frame, False

    check_guard = unittest.mock.Mock(side_effect=guard)
    runtime.set_capture_guard(check_guard)
    frame = runtime.capture()
    check_guard.assert_called_once()
    assert runtime.last_frame() is frame
    assert check_guard.call_args.args[1] is frame
    window.capture_content.assert_called_once_with()
    window.capture.assert_not_called()
    window.click.assert_not_called()


def test_emulator_shop_trial_stays_under_runtime_guard(monkeypatch, tmp_path):
    window = unittest.mock.MagicMock()
    regular = np.zeros((1080, 1920, 3), dtype=np.uint8)
    trial = np.ones_like(regular)
    window.capture_content.return_value = regular
    window.capture_shop_trial.return_value = trial
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "Epic7Window", lambda: window)
    monkeypatch.setattr(main_module, "_make_stop_requested", lambda *_: None)
    active = False
    runtime = main_module._build_runtime(
        "shop_refresh", dry_run=False, capture_trial_active=lambda: active,
    )
    guard = unittest.mock.Mock(side_effect=lambda _, frame: (frame, False))
    runtime.set_capture_guard(guard)
    assert runtime.capture()[0, 0, 0] == 0
    active = True
    runtime.popup_guard_light = True
    assert runtime.capture()[0, 0, 0] == 1
    runtime.click((100, 28), "shop-test")
    window.click_shop_trial.assert_called_once_with((100, 28), runtime.check_stop)
    runtime.popup_guard_light = False
    assert runtime.capture()[0, 0, 0] == 0
    runtime.click((100, 28), "normal-test")
    window.click_content.assert_called_once_with((100, 28))
    assert window.capture_content.call_count == 2
    window.capture_shop_trial.assert_called_once_with(runtime.check_stop)
    assert guard.call_count == 3
    window.click.assert_not_called()


def test_default_runtime_does_not_reinterpret_invalid_physical_capture(monkeypatch, tmp_path):
    window = unittest.mock.MagicMock()
    window.capture_content.return_value = np.zeros((1132, 1982, 3), dtype=np.uint8)
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "Epic7Window", lambda: window)
    runtime = main_module._build_runtime("story", dry_run=True, window_backend="emulator")
    guard = unittest.mock.Mock()
    runtime.set_capture_guard(guard)

    with pytest.raises(SceneEvidenceUnconfirmed, match="原图取图通道收到不兼容画面"):
        runtime.capture()
    assert runtime.last_frame() is None
    guard.assert_not_called()
    window.capture.assert_not_called()
    window.click.assert_not_called()


@pytest.mark.parametrize(("backend", "factory"), [("pc", "Epic7PcWindow"), ("emulator", "Epic7Window")])
def test_landscape_input_dispatch_has_no_old_backend_fallback(monkeypatch, tmp_path, backend, factory):
    window = unittest.mock.MagicMock()
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, factory, lambda: window)
    monkeypatch.setattr(main_module, "_make_stop_requested", lambda *_: None)
    runtime = main_module._build_runtime("story", dry_run=False, window_backend=backend)

    window.capture_content.return_value = np.zeros((1080, 1920, 3), dtype=np.uint8)
    runtime.capture()
    runtime.click((1919, 1079), "test-bottom-right")
    runtime.click((0, 0), "wake-campfire-ui")
    runtime.swipe((0, 0), (1919, 1079), 300, "test-drag")
    runtime.back()
    window.click_content.assert_called_once_with((1919, 1079))
    window.wake_content.assert_called_once_with((0, 0))
    window.swipe_content.assert_called_once_with((0, 0), (1919, 1079), 300)
    window.back.assert_called_once_with()

    with pytest.raises(RuntimeError, match="游戏内容外"):
        runtime.click((0, -1), "reject-above-top")
    with pytest.raises(RuntimeError, match="游戏内容外"):
        runtime.swipe((0, 0), (1920, 0), 300, "reject-right-padding")
    assert window.click_content.call_count == window.swipe_content.call_count == 1
    window.click.assert_not_called()
    window.wake.assert_not_called()
    window.swipe.assert_not_called()


def test_community_portrait_never_uses_landscape_projection(monkeypatch, tmp_path):
    from auto_game_unified.games.epic7.community import attach_dual_channel

    window = unittest.mock.MagicMock()
    portrait = unittest.mock.MagicMock()
    portrait.is_portrait.return_value = True
    portrait.capture.return_value = np.zeros((1920, 1080, 3), dtype=np.uint8)
    window.capture_content.return_value = np.zeros((1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "Epic7Window", lambda: window)
    monkeypatch.setattr(main_module, "_make_stop_requested", lambda *_: None)
    runtime = main_module._build_runtime("community", dry_run=False)

    switch = attach_dual_channel(runtime, portrait)
    switch.expect("portrait")
    with pytest.raises(SceneEvidenceUnconfirmed, match="尚未取得本次通道有效画面"):
        runtime.click((100, 24), "unproved-portrait-tap")
    runtime.capture()
    runtime.click((100, 24), "portrait-tap")
    runtime.swipe((100, 1600), (100, 1100), 300, "portrait-scroll")
    portrait.click.assert_called_once_with((100, 24))
    portrait.swipe.assert_called_once_with((100, 1600), (100, 1100), 300)
    window.click_content.assert_not_called()
    window.swipe_content.assert_not_called()

    portrait.is_portrait.return_value = False
    switch.demote_to_landscape()
    runtime.capture()
    runtime.click((100, 28), "landscape-tap")
    window.click_content.assert_called_once_with((100, 28))


@pytest.mark.parametrize(
    ("registered", "backend", "dry_run", "enabled", "expected"),
    [(True, "emulator", False, None, 1), (False, "emulator", False, None, 0),
     (True, "emulator", False, True, 1), (False, "emulator", False, True, 0),
     (True, "pc", False, True, 0), (True, "emulator", True, True, 0),
     (True, "emulator", False, False, 0)],
)
def test_run_mode_uses_declared_capture_trial_only_after_navigation(
    monkeypatch, tmp_path, registered, backend, dry_run, enabled, expected,
):
    from auto_game_unified.core.emulator_adb import SHOP_ADB_RAW_TRIAL_ENV

    window = unittest.mock.MagicMock()
    window.ensure_render_size.return_value = None
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    window.capture_content.return_value = frame
    window.capture_shop_trial.return_value = np.ones_like(frame)
    if enabled is None:
        monkeypatch.delenv(SHOP_ADB_RAW_TRIAL_ENV, raising=False)
    else:
        monkeypatch.setenv(SHOP_ADB_RAW_TRIAL_ENV, "1" if enabled else "0")
    monkeypatch.delenv(main_module.FAILURE_WINDOW_ENV, raising=False)
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "Epic7Window", lambda: window)
    monkeypatch.setattr(main_module, "Epic7PcWindow", lambda: window)
    monkeypatch.setattr(main_module, "_make_stop_requested", lambda *_: None)
    monkeypatch.setattr(main_module, "validate_production_resources", lambda *_: None)
    monkeypatch.setattr(main_module, "build_navigation_templates", lambda *_: None)
    monkeypatch.setattr(main_module, "Epic7Navigator", unittest.mock.MagicMock())
    guard = unittest.mock.Mock(side_effect=lambda _, captured: (captured, False))
    monkeypatch.setattr(main_module, "build_route_popup_guard",
                        lambda *_a, **_k: guard)
    observed = []

    def enter(_spec, _machine, _navigator, runtime, _home_return):
        observed.append(int(runtime.capture()[0, 0, 0]))
        window.capture_shop_trial.assert_not_called()

    class Runner:
        def __init__(self, _machine, runtime, **_options):
            self.runtime = runtime

        def run(self, max_cycles=None):
            self.runtime.popup_guard_light = True
            observed.append(int(self.runtime.capture()[0, 0, 0]))
            self.runtime.popup_guard_light = False
            observed.append(int(self.runtime.capture()[0, 0, 0]))
            return 1

    monkeypatch.setattr(main_module, "_enter_mode", enter)
    spec = replace(get_mode("shop_refresh" if registered else "story"),
                   name="test_registered_trial", preflight=None, runner_options=None,
                   runner_type=Runner)
    result = main_module.run_mode(spec=spec, start_state=spec.default_state,
                                  dry_run=dry_run, max_cycles=1, window_backend=backend)
    assert result.completed_cycles == 1
    assert observed == ([expected, 0] if dry_run else [0, expected, 0])
    assert window.capture_shop_trial.call_count == expected
    assert guard.call_count == (0 if dry_run else 3)
    window.click_content.assert_not_called()


@pytest.mark.parametrize("mode,package,backend,enabled", [
    ("story", "com.stove.epic7.google", "emulator", True),
    ("story", "com.stove.epic7.google.kbinstaller", "emulator", True),
    ("story", "com.zlongame.cn.epicseven", "emulator", False),
    ("story", "com.zlongame.cn.epicseven.bilibili", "emulator", False),
    ("story", "com.stove.epic7.google.unknown", "emulator", False),
    ("story", "", "emulator", False),
    ("story", "com.stove.epic7.google", "pc", False),
    ("shop_refresh", "com.stove.epic7.google", "emulator", False),
])
def test_runtime_selects_visual_profile_from_verified_package(monkeypatch, tmp_path, mode, package, backend, enabled):
    from auto_game_unified.core import matcher
    from auto_game_unified.core.vision_session import vision_execution

    window = unittest.mock.MagicMock()
    window.game_package = package
    window.capture_content.return_value = np.zeros((1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr(main_module, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "Epic7Window" if backend == "emulator" else "Epic7PcWindow", lambda: window)
    with vision_execution(backend):
        runtime = main_module._build_runtime(mode, dry_run=True, window_backend=backend)
        assert matcher.active_backend() == backend
        assert matcher.overseas_text_enabled() is enabled
        # Identification never needs another screenshot or a separate ADB call.
        window.capture_content.assert_not_called()
        runtime.capture_unguarded()
        window.capture_content.assert_called_once()
    assert not matcher.overseas_text_enabled()
