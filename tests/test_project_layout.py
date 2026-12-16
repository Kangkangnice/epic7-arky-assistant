from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ProjectLayoutTests(unittest.TestCase):
    def test_epic7_global_fixture_set_exists(self):
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_global"
        self.assertEqual(
            {
                "friendship_points_pc_20260830.png",
                "intimacy_level_up_live_20260815.png",
                # 亲密度提升弹窗紧凑版（无「解锁的附加功能」块，标题随内容高度下移）。
                "intimacy_level_up_short_live_20261216.png",
                "network_disconnected.png",
                # 断网提示与按钮的交叉渲染正例。
                "network_disconnected_live_20261004.png",
                # PC 英雄详情断网正例；不得与重连成功通知混淆。
                "network_disconnected_pc_hero_20261103.png",
                # 开战确认正例；「不再显示」会提交开战。
                "battle_start_confirm_emulator_live_20261129.png",
                "network_reconnect.png",
                "network_reconnect_navigation.png",
                # PC 网络重连文字渲染变体。
                "network_reconnect_pc_live_20261101.png",
                # 支线故事通知；插画及正文可变，使用标题和关闭控件。
                "side_story_notice_pc_live_20261101.png",
                # PC 通关后获得星星奖励的通知正例。
                "reward_notice_pc_live_20261101.png",
                # PC 骑士团领取支援物品弹窗。
                "gift_claim_pc_live_20261102.png",
                # 快捷菜单宠物礼物角标正例。
                "pet_gift_live_20260928.png",
                # 横屏 WebView 网络错误正例，与模态断网提示区分；长条锚点 1.0000，断网提示最高 0.31（阈 0.88）。
                "web_network_error_live_20261007.png",
                # 段位升级奖励正例；通用关闭文字在英雄合成结果页也可命中（0.9548）。
                "arena_rank_reward_live_20261020.png",
                # 竞技场入口的防守战报覆盖层，与战后段位奖励区分。
                "battle_record_live_20261030.png",
                # 骑士团成长 Rank 提升覆盖层。
                "knights_growth_rank_live_20261030.png",
                # PC 账号 Rank 提升通知正例。
                "account_rank_up_pc_live_20261102.png",
                # 模拟器账号升级（行动力上限变化），与 Rank 提升通知区分。
                "account_level_up_emulator_live_20261122.png",
                # 模拟器新手教学期间常驻跳过教学控件。
                "tutorial_skip_emulator_live_20261122.png",
                # PC 日期变更通知正例；标题 208x49，标定反例最高 0.5517。
                "date_change_pc_live_20261103.png",
                # PC 每日登录奖励正例；标题 304x49，标定反例最高 0.5703。
                "login_reward_pc_live_20261103.png",
                # PC 断网文字尺寸变体（字高 26/25、字宽 361/346）；标定缩放 0.97 得分 0.9335。
                "network_reconnect_pc_story_20261105.png",
                # 教学解锁遮罩；标题裁剪排除可变角色名，4 帧标定 0.9999~1.0000，360 张反例最高 0.4323。
                "tutorial_unlock_pc_live_20261106.png",
                # PC 新手教学控件遮挡快捷菜单。
                "tutorial_skip_pc_live_20261106.png",
                # PC 段位升级奖励文字渲染变体。
                "arena_rank_reward_pc_live_20261106.png",
                # PC 解锁缘分（贝洛妮卡）正例。
                "relationship_unlock_pc_live_20261107.png",
                # 模拟器解锁缘分（尤娜）正例。
                "relationship_unlock_emulator_live_20261122.png",
                # PC 宠物礼物角标；用户截图还原为 1982x1132 画布。
                "pet_gift_pc_live_20261107.png",
                # 背包已满及关闭后页面正反例。
                "equipment_bag_full_emulator_live_20261118.png",
                "equipment_bag_full_dismissed_emulator_live_20261118.png",
                # 未知通知正例；通用关闭判据仅在显式授权时可用。
                "unregistered_click_close_live_20261122.png",
                # 未知通知两张箭头落点正例；文字行 y=773/834，箭头在 y=885 附近。
                "unregistered_click_close_with_arrow_live_20261122.png",
                "unregistered_click_close_with_arrow_second_live_20261122.png",
            },
            {path.name for path in fixture_dir.glob("*.png")},
        )

    def test_epic7_arena_fixture_set_exists(self):
        expected = {
            "list.png",
            # NPC 与交战对手为同一页的不同列表。
            "npc_list.png",
            # 每周排名开始覆盖层。
            "weekly_rank_start_popup.png",
            # 每周排名奖励选择与领取的正例。
            "weekly_rank_select_popup.png",
            "selected.png",
            "team.png",
            "battle.png",
            "battle_auto_dead_one_live_20260814.png",
            "battle_auto_dead_three_live_20260814.png",
            "battle_manual_stuck_live_20260814.png",
            "battle_skill_animation_live_20260825.png",
            "battle_auto_off_enemy_turn_live_20260826.png",
            "result.png",
            # 竞技场负场结算正例。
            "result_defeat_live_20260925.png",
            "rank_confirm.png",
            "rank_promotion_master.png",
            "no_ticket.png",
            "friendship_ticket_offer_live_20260826.png",
            "failed_first_opponent.png",
            "free_refresh_confirm_live_20260814.png",
            "gold_refresh_confirm_live_20261207.png",
            "gold_refresh_confirm_pc_live_20261206.png",
            "quick_battle_selected_live_20260826.png",
            "normal_battle_ready_live_20260826.png",
            # 快速战斗实机：点击后仍停在队伍页、等待页过场动画两帧、胜场结算两帧、负场结算。
            "quick_vs_after_click_live_20261209.png",
            "quick_wait_early_live_20261209.png",
            "quick_wait_live_20261209.png",
            "quick_result_victory_particles_live_20261209.png",
            "quick_result_victory_live_20261209.png",
            "quick_result_defeat_live_20261209.png",
            # 快速对战次数用尽：宽按钮变回普通「战斗开始」、闪电入口带「+」角标；
            # 点击后弹出的天空石购买弹窗（只留证，不购买）。
            "quick_exhausted_team_live_20261209.png",
            "quick_count_purchase_popup_live_20261209.png",
            # 购买旗帜弹窗及次数耗尽收尾证据。
            "ticket_exhausted_popup.png",
            # PC 购买旗帜弹窗回放正例。
            "ticket_purchase_popup_pc_live_20261101.png",
            # PC 胜场结算页；购买弹窗反例。
            "result_victory_pc_live_20261101.png",
            # PC 段位 VS 确认页。
            "arena_vs_confirm_pc_live_20261102.png",
            # 队伍选择页上的旗帜购买弹窗渲染变体。
            "arena_purchase_popup_team_pc_live_20261102.png",
            # PC 段位提升弹窗正例。
            "rank_promotion_pc_live_20261103.png",
            # 刷新确认覆盖层；半透明遮罩会影响底页红色状态，禁止当作安全对手列表。
            "free_refresh_confirm_pc_live_20261107.png",
            # 每周对战奖励可领/已领两态：图标均命中，需红点区分。
            "weekly_reward_claimable_live_20261117.png",
            "weekly_reward_claimed_live_20261117.png",
            # 竞技场战斗记录页签；用于导航回切及枢纽锚点审计。
            "arena_other_tab_live_20261124.png",
            "npc_ranked_list_pc_live_20261203.png",
            "weekly_rank_choice_pc_live_20261203.png",
            "weekly_rank_choice_selected_pc_live_20261203.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_arena"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_epic7_story_fixture_set_exists(self):
        expected = {
            "stage.png",
            "stage_variant.png",
            "assistant.png",
            "assistant_live_20260809.png",
            "team.png",
            "team_live_20260809.png",
            # 普通战斗队伍准备页的绿色战斗开始按钮正例。
            "team_live_20260917.png",
            # 快速战斗队伍页；宽按钮标定 0.7341，右侧切换控件 0.9883。
            "team_quick_battle_live_20260918.png",
            "story.png",
            "story_variant.png",
            "story_watch_ready_live_20260810.png",
            "story_watch_next_ep4.png",
            "stage_battle_ready_updated.png",
            "stage_prepare_battle_ep5.png",
            "friendship_points_popup.png",
            "skip_confirm.png",
            "skip_confirm_persisted_live_20260813.png",
            "stamina_popup_live_20260809.png",
            "stamina_popup_after_start_live_20260815.png",
            "battle.png",
            "battle_variant.png",
            "battle_auto_off_live_20260809.png",
            "battle_auto_on_live_20260809.png",
            "battle_auto_skill_cooldown_live_20260818.png",
            "battle_guide_warning_live_20260815.png",
            "battle_manual_skill_variant_live_20260815.png",
            "skill_animation_live_20260813.png",
            "friend_request.png",
            "reward.png",
            "clear.png",
            "bonus_reward.png",
            "results.png",
            "complete.png",
            "next_stage.png",
            # 完成故事弹窗；关闭落点为底部关闭控件，ESC 不足以退出。
            "complete_story_live_20261122.png",
            # PC 主线关卡入口共享文字锚点正例（标定 1.0000/0.9997）。
            "stage_pc_live_20261101.png",
            # PC 三按钮行动力不足弹窗；购买按钮中心 x=807，搜索框左界 760。
            "stamina_popup_pc_live_20261101.png",
            # PC 结算页上的好友申请覆盖层。
            "friend_request_pc_live_20261101.png",
            # PC 队伍准备页上的战斗指南警告。
            "battle_guide_warning_pc_live_20261107.png",
            "story_team_stage_five_pc_live_20261203.png",
            # 编队绿底进行任务（开战按钮第三种长相）的模拟器正例。
            "team_green_start_live_20261211.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_story"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_epic7_repeat_fixture_set_exists(self):
        expected = {
            "side_story.png",
            "special_book.png",
            "episode_detail.png",
            "stage_3_7.png",
            "assistant.png",
            "team.png",
            "battle.png",
            "clear.png",
            "results.png",
            "replay.png",
            "replay_assistant.png",
            # 主线与支线重新进行的不同落点回放。
            "main_story_clear.png",
            "main_story_replay.png",
            # 带「下一个难度」的重开页（PC 文字栅格化与模板不同），及其背景动画帧。
            "replay_next_difficulty_pc_live_20261210.png",
            "replay_next_difficulty_animated_pc_live_20261210.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_repeat"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_epic7_survivor_fixture_set_exists(self):
        expected = {
            # 循环的四个页面各一张，顺序即一轮的运行顺序。
            "first_card_select.png",
            "battle_live_probe.png",
            "level_up.png",
            "result.png",
            # 活动三选一实时帧；标题渲染变体。
            "level_up_live_20260916.png",
            # 三选一半透明面板及键位遮挡变体；用于文字锚点回归。
            "level_up_live_20260916_2129.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_survivor"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_epic7_world_boss_fixture_set_exists(self):
        expected = {
            # 世界首领战完整流程逐页样本。
            "lobby_with_knights.png",
            "knights_home.png",
            "worldboss_home.png",
            # 同一主页的两种状态：次数是「剩余/上限」，可打时 1/2、打完 0/2 且
            # 「选择队伍」变灰（按钮文字区 HSV 亮度 118.8 → 49.8）。两张都要留，
            # 是判断「还有没有次数」的回归证据。
            "worldboss_home_exhausted.png",
            # 未开放或次数耗尽时显示管理辅助队伍。
            "worldboss_home_manage_support_team.png",
            "team_select.png",
            "team_config.png",
            # 体力 17 < 20 时弹出的全局体力弹窗，与 story 共用同一套模板
            # （实测 stamina_popup 0.9999 / material 0.9895 / confirm 1.0000）。
            "stamina_popup.png",
            "battle_result.png",
            "level_reward.png",
            "level_reward_pc_live_20261203.png",
            # 签到覆盖层及关闭后主页；底页入口分数参考 0.9890/0.4477。
            "knights_signin_popup.png",
            "knights_home_after_popup.png",
            # 领取支援物品弹窗覆盖骑士团主页。
            "gift_support_popup.png",
            # 每周骑士团点数奖励弹窗正例。
            "knights_weekly_reward_popup.png",
            # 配置队伍完成态；与未配置态成对（蓝/橙按钮）。
            "team_config_configured.png",
            # 2026-09-22 「战斗开始」的**出口标志**：战斗画面本身没有稳定标题可裁模板，
            # 靠 battle_controls.battle_scene_visible（右上控制区 + 左侧行动顺序）
            # 判。这张图是「战斗画面已出现」的正例，用来守住「看到战斗画面才移交监督」。
            "battle.png",
            # 真实首领战布局；1920x1080 按 (0,+52) 还原生产画布。跳过控件正常帧与技能动画隐藏 UI 帧成对。
            "battle_live_skip.png",
            "battle_skill_anim.png",
            # 0/2 时仍有可领宝箱；1920x1080 按 (0,+52) 还原画布，验证先领奖再判次数。
            "worldboss_home_chest_claimable.png",
            # 领取后的绿色对勾态；可领模板分数参考 0.7085。
            "worldboss_home_chest_claimed.png",
            # 已领绿勾的困难反例：可领模板得分 0.8069，单靠匹配不足以排除，需亮度判据。
            "worldboss_home_chest_claimed_dark.png",
            # 第二个宝箱可领态；已领与可领亮度比标定参考 1.011/3.197。
            "worldboss_home_chest2_claimable.png",
            # 世界首领辅助队伍奖励覆盖层，标题与关闭控件正例。
            "worldboss_support_reward_live_20261019.png",
            # PC 世界首领战及骑士团流程整屏回放样本，覆盖文字渲染差异。
            "knights_home_pc_live_20261103.png",
            "worldboss_home_pc_live_20261103.png",
            "team_select_pc_live_20261103.png",
            "team_config_pc_live_20261103.png",
            # 战斗页：抓的是**跳过按钮仍在**的那一段（不是技能演出帧）。
            "battle_pc_live_20261103.png",
            # 结算页：分数 2,685,243、MVP 头像、右下「确认」。这张同时是
            # result_title 的正例，以及「奖励弹窗必须靠 forbidden 排他」的对照组。
            "battle_result_pc_live_20261103.png",
            # PC 骑士团签到达成度奖励弹窗正例。
            "knights_signin_popup_pc_live_20261108.png",
            # 2/2、1/2、0/2 次数读取与准入回归。
            "worldboss_home_2of2_live_20261127.png",
            "level_reward_opened_pc_live_20261205.png",
            # A+ 结算帧：半透明面板底色随战斗画面变，result_title 原样/低通
            # 仅 0.51~0.55，是前景白字身份通道的正例。
            "battle_result_a_plus_live_20261210.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_world_boss"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_epic7_knights_donation_fixture_set_exists(self):
        expected = {
            # 骑士团主页红点变体；红点不参与进活动决策，入口匹配参考 0.9259。
            "guild_home_with_dot.png",
            "guild_home_no_dot.png",
            # 资源支援页两张一组：一屏放不下时才需要下滑（列表会重排，不许按固定坐标点）。
            "support_page.png",
            "support_page_scrolled.png",
            # 双支援按钮样本及确认框，验证逐行选择与确认。
            "support_page_two_buttons.png",
            "support_confirm.png",
            # 上方行持有 1、需要 2；材料不足跳过，并提供需求数字 2/4 字模来源。
            "support_page_short_material.png",
            # 「请求支援」弹窗两张一组：未选中 / 已选中「下级精灵之花」。
            # 这两张互为对方最强的干扰源（实测 0.8279 / 0.7878），是 0.88 / 0.85 两个
            # 非默认阈值的全部依据，必须成对留着。
            "request_popup.png",
            "request_popup_selected.png",
            # 支援成功后的「获得奖励」弹窗（游戏通用对话框，实机确认点哪里都能关）。
            "reward_popup.png",
            # 每周任务页两张一组：有可领档位（角标 + 领取按钮都在）/ 全都领完了。
            # 已领完那张上「骑士团点数」原位会留下字体/宝箱碎片（面积 43/22/50/20），
            # 是角标判据「面积下限 60」的回归依据。
            "weekly_tasks_claimable.png",
            "weekly_tasks_claimed.png",
            # 1500 档可领奖样本，角标中心 (1260,286)，验证整条里程碑带而非固定小框。
            "weekly_tasks_claimable_at_1500.png",
            # 200/200 满额但绿按钮仍亮；与 30/200、90/200 反例区分。
            "support_limit_full.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_knights_donation"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_epic7_sanctuary_fixture_set_exists(self):
        """圣域收菜的 18 张夹具，每一张都有不能删的理由。

        ⚠️ 这张表是**故意的紧**：``epic7_sanctuary`` 是本仓库最新的路线夹具，
        而它的判据只有「领取奖励」一个锚点 —— 判据准不准，全靠这批帧覆盖了
        「可领 / 不可领 / 弹窗 / 淡入」这四种画面。少一张就少一种反例。
        """
        expected = {
            # 大厅两帧：接力探针必须在这两帧上都不接管（否则会跳过「进圣域」）。
            "lobby_entry.png",
            "lobby_entry_b.png",
            # 点完「圣域」那一瞬间的过渡帧：``forest_row`` 只有 0.2417 ⇒ 必须认不出。
            # 它是「淡入帧不许当成已到位」这条判据的唯一物证。
            "lobby_after_click.png",
            # 圣域主页（三个来源：刚进圣域 / 从精灵之森返回 / 准备回大厅）
            "home.png",
            "home_from_forest.png",
            "home_before_leaving.png",
            # 精灵之森 · 两行可领。``_00`` 是模板来源帧；``_08`` 是 12 帧连拍里
            # **分数最低**的那张（闪烁把分数压到 0.9733/0.9744），也是
            # 「按位置排序而不是按分数排序」的回归依据（这一帧第 1 行分数
            # 反而**低于**第 2 行）；``_old`` 是另一天拍的另一张，用于多样性。
            "forest_two_claimable_00.png",
            "forest_two_claimable_05.png",
            "forest_two_claimable_08.png",
            "forest_two_claimable_entry.png",
            "forest_two_claimable_old.png",
            # 精灵之森 · 只剩第 2 行可领（``_after_penguin`` 是领掉企鹅、关掉弹窗后
            # 那一帧：第 1 行已变倒计时）。
            "forest_spring_only.png",
            "forest_after_penguin.png",
            # 精灵之森 · 三行全在倒计时（本轮收工态）。
            "forest_all_done.png",
            # 精灵之森 · 三行全在倒计时**且「照料」按钮亮着**（按钮可点的那一态）。
            # ⚠️ 它与 ``forest_all_done`` 的差别**只有那一颗按钮**（三行状态一模一样），
            # 所以这两张天然成对：一张「按钮亮 = 可点」、一张「按钮灰 = 冷却中」。
            # 它还顺带覆盖了**白天背景**这一形态 —— 其余森林帧都是夜景，
            # 而圣域是昼夜场景（这正是不许用「绝对亮度」判亮/灰的原因）。
            "forest_care_ready.png",
            # 领取完成弹窗。``popup_penguin_after6s`` 是**弹出 6 秒后**才拍的 ——
            # 它是「弹窗不会自己消失、必须点掉」这条结论的唯一物证（用户口述
            # 「也不需要你点」被它证伪）；``popup_spring`` 是另一个弹窗（标题与
            # 物品图标都不一样），用来守住「只有『点击关闭』四个字是稳定的」。
            "popup_penguin.png",
            "popup_penguin_after6s.png",
            "popup_penguin_before_close.png",
            "popup_spring.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_sanctuary"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_sanctuary_templates_exist(self):
        """圣域的 5 张路线锚点和大厅入口图标、文字。

        5 张路线锚点里 ``forest_row`` 身兼两职（圣域主页的页面判据 + 进精灵之森的
        点击目标），``claim_text`` 是唯一的「可领」判据，``care_text`` 只回答
        「照料按钮在不在」（能不能点由**文字白不白**另判，见 ``probe_care``）。
        ``sanctuary_title.png``（左上角「圣域」标题）**刻意不存在** —— 它被全库
        扫描否掉了：``epic7_repeat/stage_3_7.png`` 的标题叫「圣域最深处」，
        前两个字恰好就是「圣域」⇒ 那张 2 字模板在那里得 0.9784（越阈）。
        """
        sanctuary = ROOT / "games" / "epic7" / "templates" / "sanctuary"
        self.assertEqual(
            {
                "forest_row.png",
                "forest_title.png",
                "claim_text.png",
                "popup_close.png",
                "care_text.png",
            },
            {path.name for path in sanctuary.glob("*.png")},
        )
        navigation = ROOT / "games" / "epic7" / "templates" / "navigation"
        self.assertTrue((navigation / "lobby_sanctuary.png").is_file())
        self.assertTrue((navigation / "lobby_sanctuary_text_white.png").is_file())

    def test_epic7_community_fixture_set_exists(self):
        """社区签到的 19 张竖屏夹具，每一张都有不能删的理由。

        ⚠️ 这批帧是**唯一**能证明「竖屏判据真的分得开」的物证：社区是网页（H5），
        我们的判据全是「区域限定模板匹配」，跨帧能不能认全靠这批帧覆盖够不够杂。

        ⚠️ 两个**名字会骗人**的地方，删之前先看清楚：

        - ``exchange_center_live_20261006`` 其实是**空列表态**
          （判出来是 ``exchange_empty``），而 ``exchange_after_redeem`` 才是**正常的**
          兑换中心。这两张必须成对留：只留一张，就再也证明不了「空列表不会被当成
          正常兑换中心去点商品卡」。
        - ``tasks_one_browse_done`` 实测读出来是**第 2 行（点赞）已完成**、第 1/3 行
          未完成（见 ``test_community_pages.py::test_reads_task_rows_on_every_known_layout``）。
          名字与画面**不一致**，别照名字推内容。

        ``tasks_fresh`` 是 1103x1899 的**窗口客户区**截图（另一条采集通道、带雷电自己的
        边框），坐标系与 ``adb screencap`` 的 1080x1920 不是同一个口径 ⇒ 它只给读数
        测试用，不进判页夹具表（``test_community_pages`` 里有一条口径守卫钉着这件事）。

        2026-10-07 补的四张，每一张都对应一个**没它就没法验**的判据：

        - ``feed_before_signin`` / ``feed_after_signin`` —— 同一页的**未签到 / 已签到**
          两态。``feed_signin_state`` 是「看颜色（饱和度 49.1 vs 0.0）」的判据，
          少一张就只剩单边样本，谁改了阈值都不会红。
        - ``signin_success`` —— 「签到成功！」弹窗。它既是 ``signin_done`` 锚点的唯一
          来源帧，也是「压暗背板会被读成已签到」那条亮度闸门的**唯一物证**
          （没有它，``feed_signin_state`` 那道闸门就是空口白话）。
        - ``exchange_before_redeem`` —— 兑换中心**一件都还没兑**的那一态
          （920 分 / 0-2、0-1、0-1、0-1）。原来只有「兑过一次」的帧，
          ``plan_redeem`` 挑卡 1 的第一遍路径没有正样本。

        2026-10-07 傍晚补的两张（现场采集，同一次会话连滚 6 屏）：

        - ``feed_cards_mixed`` —— 一屏里**同时有**一颗已点赞的（实心青绿，y≈780）
          和一颗没点过的（空心描边，y≈1333）。这是 ``card_like_off`` 模板分离度的
          **唯一物证**：没有它，「模板只认没点过那颗」就只是一句空话。
        - ``feed_cards_all_todo`` —— 一屏里两颗都没点过（y≈880 / y≈1690）。
          钉住「同一屏有多颗候选时取最靠上的那颗」，以及「y 随卡片高度漂
          （880 vs 1690，同一帧内差 810px）」这件事本身。

        ⚠️ 这两张**一起**才说明问题：只留 mixed，「y 漂」证不了；只留 all_todo，
        「不会误认已点赞的那颗」证不了。

        2026-10-08 补的一张（现场采集，就是卡死那一刻的画面）：

        - ``image_viewer`` —— **帖子里的图片被点开放大成全屏**。它既是 ``image_viewer``
          那档**结构性判据**（上下两条全黑带占 0.8370）的唯一正样本，也是**负样本的
          基准线**：``test_community_pages`` 拿它跟另外 18 张逐张比黑行占比
          （其余全部 **0.0000**，阈值 0.60 坐在 0.8 宽的空档正中）。
          删了它 ⇒ 「查看器认得出来」与「别的页不会误判成查看器」两条同时失去物证。
          ⚠️ 它同时也是 ``feed_cards_all_todo`` 那次误点的**结果帧**：
          盲坐标 ``(400, 1450)`` 落在卡片 2 的图片带里。

        2026-10-09 补的一张（现场采集，用户报「兑换按钮滑下去了找不着」那一刻）：

        - ``feed_grid_at_top`` —— 往回滚到**真正的顶部**之后的信息流。四宫格里的
          「兑换」图标落在 **y=275**，而原来 ``FEED_ICON_STRIP`` 只搜 y 380~680
          ⇒ ``feed_exchange_icon_visible()`` 在这张上恒判「看不见」，往回滚 3 次全白滚、
          最后报 ``CommunityDataMissing`` 收手。**滚回来是对的，是尺子错了。**
          ⚠️ 它是「搜索带必须同时罩住 y=532（未滚动）与 y=275（滚到顶）」这条规矩的
          唯一物证：删了它，搜索带上沿再被改回 380 也不会有任何用例变红。
          实测：这张 1.0000（图标 y=275）、``feed_list`` 1.0000（y=532），
          而真滚走的 ``feed_cards_mixed`` 0.7080 ⇒ 阈值 0.82 坐在空档里。
        """
        expected = {
            "feed_list_live_20261006.png",
            "post_detail_live_20261006.png",
            "share_sheet_live_20261006.png",
            "tasks_one_browse_done_live_20261006.png",
            "tasks_all_done_live_20261006.png",
            "tasks_fresh_live_20261006.png",
            "exchange_center_live_20261006.png",
            "exchange_after_redeem_live_20261006.png",
            "item_detail_live_20261006.png",
            "order_confirm_live_20261006.png",
            "redeem_success_live_20261006.png",
            "network_error_live_20261006.png",
            "feed_before_signin_live_20261007.png",
            "feed_after_signin_live_20261007.png",
            "signin_success_live_20261007.png",
            "exchange_before_redeem_live_20261007.png",
            "feed_cards_mixed_live_20261007.png",
            "feed_cards_all_todo_live_20261007.png",
            "image_viewer_live_20261008.png",
            "feed_grid_at_top_live_20261009.png",
            # 陌生作者主页逃生回归帧。
            "stranger_account_page_live_20261018.png",
            # 积分余额 950 的数字 5 识别回归。
            "exchange_balance_950_live_20261115.png",
            # 待签日历「领」角标正例及已签态反例来源。
            "tasks_signin_todo_live_20261123.png",
            # 首页底栏及帖子箭头位移 (1,2) 回归；4px 容差标定后得分 0.9981/1.0000，阈值仍为 0.82。
            "feed_home_shifted_live_20261126.png",
            "post_detail_shifted_live_20261126.png",
            # 任务页紧排版（128px 行距）现场：固定行带读成 unknown 的那一帧。
            "tasks_rows_tight_live_20261213.png",
            # 浏览任务把三周年配图底边当正文点开的现场帧；官方帖「官」字标定位回归靶子。
            "feed_official_badges_live_20261214.png",
        }
        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_community"
        self.assertEqual(expected, {path.name for path in fixture_dir.glob("*.png")})

    def test_community_templates_exist(self):
        """社区路线的三批模板：判页 14 张 + 字模 10 张 + 导航入口 4 张。

        - ``pages/`` 里 11 个页面判据 + 2 个任务按钮长相（``task_todo`` / ``task_done``）
          + 2 个任务行标题（``task_title_browse`` / ``task_title_share``，行距变了靠它们
          现找行位置）
          + 1 张卡片 👍（``card_like_off``，**空心描边**=还没点过那颗）
          + 1 张官方帖标题「官」字标（``feed_official_badge``，浏览帖子点标中心）；
          判据型模板**一律不许缺**（``build_page_templates`` 是 fail-closed 的）。
        - ``digits/`` 十张字模，缺一张都会让积分/限购读数安静地失效。
        - ``strings/`` 是**备用路径**（整串模板，不在生产上）—— 修的时候别把它当判据。
        """
        templates = ROOT / "games" / "epic7" / "templates" / "community"
        self.assertEqual(
            {
                "feed_home.png",
                "exchange_center.png",
                "exchange_empty.png",
                "tasks_page.png",
                "item_detail.png",
                "order_confirm.png",
                "redeem_done.png",
                "share_sheet.png",
                "post_detail.png",
                "network_error.png",
                "signin_done.png",
                "task_todo.png",
                "task_done.png",
                "task_title_browse.png",
                "task_title_share.png",
                "card_like_off.png",
                "feed_icon_exchange.png",
                "feed_official_badge.png",
                # 待签「领」角标为必需判据模板，缺失时拒绝继续。
                "tasks_signin_claim.png",
            },
            {path.name for path in (templates / "pages").glob("*.png")},
        )
        self.assertEqual(
            {f"{digit}.png" for digit in range(10)},
            {path.name for path in (templates / "digits").glob("*.png")},
        )
        navigation = ROOT / "games" / "epic7" / "templates" / "navigation"
        for name in (
            "lobby_activity.png",
            "activity_more.png",
            "web_activity_gate.png",
            "web_community.png",
        ):
            self.assertTrue((navigation / name).is_file(), name)

    def test_every_route_is_known_to_the_local_check_gate(self):
        """每条路线都要在 `tools/check.py` 的路线表里登记。

        漏登记的后果不是「测试漏跑」——恰恰相反，是**反向**的：`route_of()` 认不出
        这个文件属于哪条路线，定向判定就退回全量。全量本身是安全的，所以不会有任何
        测试因此变红，只是改的人会奇怪「改一行怎么跑了 9 分半」（世界首领战 2026-09-23
        实测）。正因为它是「安静地变慢」而不是「响亮地失败」，才只能靠这条护栏盯着。
        """

        from auto_game_unified.games.epic7.modes import MODE_SPECS
        from auto_game_unified.tools.check import ROUTE_KEYWORDS

        missing = sorted(set(MODE_SPECS) - set(ROUTE_KEYWORDS))
        self.assertEqual(
            [],
            missing,
            f"这些路线没在 tools/check.py 的 ROUTE_KEYWORDS 里登记：{missing}"
            "（漏了不会报错，只会让改这条路线的人白跑全量）",
        )

    def test_navigation_templates_for_knights_and_world_boss_exist(self):
        # 骑士团/世界首领战导航链要用的两个新锚点。都是排他锚点，必须有：
        # 骑士团主页与首领战主页顶部标题完全相同，只有靠这两个按钮区分得开。
        navigation = ROOT / "games" / "epic7" / "templates" / "navigation"
        for name in (
            "lobby_knights.png",
            "worldboss_entry.png",
            # 骑士团签到弹窗的两个锚点（标题 + 点击关闭），双锚点同时命中才算。
            "knights_signin_title.png",
            "knights_signin_close.png",
            # 「领取支援物品」弹窗的两个锚点，同样双锚点同时命中才算。
            "gift_support_title.png",
            "gift_support_close.png",
            # 「获得每周骑士团点数奖励」弹窗（每周一结算）的两个锚点，双锚点同时命中。
            "knights_weekly_reward_title.png",
            "knights_weekly_reward_close.png",
            # WebView 网络错误：长条排他证据，圆钮 X 定位关闭；正常网页也可命中 X，不能单独判页。
            "web_network_message.png",
            "web_error_close.png",
            # 段位升级奖励标题用于排他，通用关闭文字仅定位点击点。
            "arena_rank_reward_title.png",
            "arena_rank_reward_close.png",
        ):
            self.assertTrue((navigation / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
