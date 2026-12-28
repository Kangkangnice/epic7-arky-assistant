#129 原图回归重复路径收敛台账

固定 A = 9ef2070faf3da03a68377e5025ae734ec1cbdeb1，B = 826c957c0879f1ea9da4abf15b34b4f3cd33b667。每一项保留 PC、模拟器各一条互相独立的完整业务回放；两端从同一套真实素材各自经过真实 Runtime/Runner/模式入口，不用一端结果抵充另一端。A两条节点的回放调用及参数完全一致；B把A原图守卫（capture_unguarded + capture 两层，uint8 RGB 1920×1080）移到保留节点。原图域拒绝、社区竖屏、路由装配、竞技场默认与自建工厂、负例均未删。

下表列出 default_raw_cutover_gate.py 原节点 → 保留节点（每项均两个backend）；精确完整 pytest node ID 见 emulator-pairs.json / pc-pairs.json。实际动态逐帧 SHA、物理输入、模板读取、RunResult/每日退出码及业务日志，由独立 Windows 审计工件产生；审计未结束前不宣称等价实验证实。

|旧节点|保留节点（文件/方法）|原图链、动作与收尾|
|---|---|---|
|archived_route…[backend-sanctuary]|shared_pc_business_replay / sanctuary_default_claim_receipts_and_closeout|lobby→sanctuary home→forest_two_claimable_00→popup_penguin→forest_after_penguin→popup_spring→forest_all_done→quick menu→lobby；分别 claim-row/dismiss 两次，领取企鹅巢穴、精灵之泉；未读取奖励数量；cycles=1、收尾无警告|
|archived_route…[backend-worldboss]|shared_pc_business_replay / world_boss_default_two_battles_receipt_and_closeout|lobby→骑士团→2/2→组队配置→开战/跳过→等级奖励/宝箱→结果确认→1/2再打一场→manage_support_team→菜单回大厅；2场/资源耗尽/自然终点/收尾无警告；保留另一条耗尽页ESC回退|
|default_expedition_receipts_and_return…|shared_pc_business_replay / expedition_battle_to_result_receipt|battle_auto_already_on_live 等3次且零输入→result确认→victory_popup关闭→expedition_list回主页→ESC回大厅；cycles=1；手动开自动分支保留|
|default_repeat_battle_receipt…|shared_pc_business_replay / repeat_battle_to_replay_receipt|team→开战→battle等3次零输入→clear→results确认→replay；cycles=1, 停重开页，不提前重开；快战切换与两轮独立保留|
|default_story_battle_receipt…|shared_pc_business_replay / story_battle_to_reward_and_next_stage|stage_battle_ready_updated→team_live→battle_auto_on等3次零输入→main_story_clear→results→complete_story→下一关→菜单回大厅；cycles=1，日志确认下一关；暗画面和失败独立保留|
|default_tower_card_receipt…|shared_pc_business_replay / tower_resume_selected_card_to_floor_receipt_and_closeout|card_selected→decide-device→result/next-floor→team_next_floor/ESC→floor_list→菜单回大厅；cycles=1、非资源耗尽，保留未证明自动战斗缺帧的原有边界|
|default_shop_drag_and_return…|shared_pc_business_replay / shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns[lobby-backend]|lobby_shop_entry→shop_scroll_top_live→(1380,798)→(1380,168), 500ms→peak等1→bottom→菜单回大厅；max_cycles=0，friendship=no，零购买零刷新；上下半段见证仍保留，模拟器trial与PC常规各执行|
|default_daily_combo…|shared_pc_daily_combo / real_daily_combo_waits_for_lobby_before_next_route[reminder-on-backend]|成就领一次关弹窗、三不同分类坐标→大厅稳定确认→圣域双领取→大厅→倒计时；实际3个点击(1807,388)(1712,315)(1842,715)/back；exit=0，倒计时11天51分，三个closeout，准确factory顺序，禁止旧capture及任何start；提醒off与非法画幅负例独立|
|default_moonlight_theater_owned_receipt…|shared_pc_remaining_routes / moonlight_theater_default_free_ticket_watch_and_reward_receipt|lobby→支线→free ticket列表→prev/enter→watch→story/story_b→clear→领奖/关闭奖励→episode_claimed→菜单回大厅；cycles=1，观览记账第1幕；无免费票取消/不买独立保留|
|default_achievement_claim_and_exit…|shared_pc_scenarios / achievement_business_completion_offline_replay[lobby-backend]|大厅→菜单→进入成就→claim-all一次→close-reward-popup一次→3分类切换3不同物理坐标→大厅；cycles=1、note=成就领取决策1次、收尾无警告；所有原断言，原canonical额外len(actions)==len(points)仍在；resume独立保留|

额外候选，不计入 B：
- 活动剧情：双端同select_pending→story_skip→skip_confirm两轮→原选择页，最终阶段名称不同，实际帧相同；cycles=1，资源耗尽、无收尾警告，禁止宣称已看完；须动态证明。
- 支线耗尽：双端同exhausted_prep→quick menu→lobby，零作战，资源耗尽；须动态证明。
- 英雄空扫描：只模拟器重复（PC只有一条）；lobby→hero list→filter/sort→再次过滤→关闭→空列表→菜单回大厅；两条都禁止confirm_transmit，旧默认测试额外禁止confirm_synthesis，迁移明确断言后动态证明。
- 制作不整理params=None与显式params={tidy:"none"}，业务帧同但默认参数装配合同不同；保留。
- 竞技场candidate_default真工厂与自建factory不同；保留。
- 世界首领另完整回放收尾耗尽页ESC，与manage_support_team收尾不同；保留。
- 全局弹窗自建最小guard与正式完整guard配置不同（reward/weekly等），不能把相同画面当相同权限；PC单弹窗重抓两条可能同输入，须合并source identity、failure_history及trace全部断言再实证。
- 导航穷举51×57实际帧锚点保留；旧7帧裁剪ROI共享验证中6帧与新manifest重叠，但lobby.png不在manifest，且裁剪身份/内存/字节检查不可删除。可以把6帧共通观察与裁剪检查同帧执行，不能为了减少7次低成本观察冒险。
- 世界首领34原图矩阵和12图ROI直接/包装读取配置一致，但12图还测direct vs located、共享内存ROI、非法宽度拒绝；保留所有合同。重叠页面检查可以同帧执行，但独立业务全流程不抵充低层安全矩阵。
