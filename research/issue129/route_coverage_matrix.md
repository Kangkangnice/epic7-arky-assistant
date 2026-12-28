# #129 现役路线回放与原图迁移门禁职责矩阵

## 基准与结论

冻结已通过正式7993节点、真实串行A/B的 `9ca6463549424acce62776d0784fe6e9aa77f8c8`。计时来自[完整单机串行结果](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52252544869)的 B 正常 TestReport.setup/call/teardown（不叠加子测试），由[只读逐节点账本](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52271155188)复算。以下既有9个相关文件275独立节点、706.667秒；不是整个全量，且这一层之外还有各路线独立判据、安全与回执单测。

33个默认原图退役门禁不是33个可删节点。12个小型入口、尺寸、后端、越界和静态旧路径契约仅约0.29秒；其21个真正完整业务回放约164秒。此前临时为迁移同时完整跑默认与显式路径；已证严格等价的部分此前退役27个全链节点（含制作参数两节点），不能重复计价。其余业务必须先按真实入口和风险归线路，而不是因旧门禁名称就删除。目标是**每种后端至少有真实完整流程、每个真实差异/危险分支独立证明；同入口同输入同业务同回执只执行一次，迁移规则由最小入口契约覆盖**。

### 现役33节点逐项职责（9ca真实耗时）

| 门禁入口（`tests/test_default_raw_cutover_gate.py`） | 节点 | 秒 | 当前判断 |
|---|---:|---:|---|
| default_landscape_publishes_unchanged_game_pixels | 2 | 0.11 | 可与共享真实Runtime原图入口2节点合并guard对象、像素、旧入口禁止；先保证错误尺寸断言不变，非性能大头 |
| community_portrait_untouched_and_return_uses_plain_landscape | 1 | 0.09 | 社区横竖切换及竖屏(110,1900)不误投横屏独有，保留 |
| selectable_routes_have_original_frame_factories | 1 | <0.01 | 所有可选新路线自动接入真实factory，现有34入口矩阵不含全部新路线，保留或统一动态枚举 |
| unsupported_capture_option_never_reaches_live_runtime | 2 | 0.01 | 旧参数或错通道触设备前拒绝，保留轻量 |
| game_runtime_does_not_import_archive_allocator | 1 | 0.03 | 生产/工具静态防旧分配器、embed旧画布再引入，保留 |
| raw_battle_controls_cannot_enter_old_resize | 1 | 0.01 | 原图未确认战斗不能误认，旧resize入口不存在，保留 |
| top_edge_readers_use_only_game_pixels | 2 | 0.02 | 剧情右顶角与艺术图唤醒色带边界反例实测，保留 |
| runtime_rejects_points_outside_original_game | 2 | 0.02 | 点击1920、拖拽1080等越界不发实际输入，可移入同双端入口负例，但不是主要收益 |
| archived_route_completes_receipts... [penguin] | 2 | 12.44 | 企鹅50只购买确认、扣费/收尾真完整唯一，保留并归路线 |
| default_craft_sells_and_returns | 2 | 17.58 | 与制作默认不整理不同，真实整理、卖出确认/回执，保留归路线 |
| default_pet_shop_drag_and_receipt | 2 | 13.59 | 真实购买/拖架与不购买路径不同，保留归路线 |
| default_knights_donation_route | 2 | 21.86 | 无红点入口、支援满额、支持确认、周任务，区别有红点版本；保留直到阶段拆分验证 |
| default_expedition_from_activity_tab | 2 | 8.78 | 活动页→赛季→远征→空传单→回厅；区别直接空传单接力，保留 |
| default_labyrinth_purchase_scroll_and_return | 2 | 40.75 | 唯一完整大厅→迷宫入场→购买/拖页→放弃→大厅，保留 |
| default_blacksmith_sale | 2 | 15.93 | 背包满实际售卖与挑战独立，保留 |
| default_hero_synthesis_receipt | 2 | 13.89 | 真实合成行为与空扫描/PC失败关闭不同，保留 |
| default_community_runs_landscape_and_portrait | 1 | 5.01 | 模拟器真实双通道、签到、任务、回横屏与收尾，保留 |
| default_arena_battle_and_receipt | 4 | 14.16 | **P0候选** 旧画布退役后真实production factory和原显式factory已同构，须完成[16→12逐trace研究](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52272223419)后把原图断言迁入现有普通/快速双端list节点，不能默认删 |
 
> 12轻量、21业务；不能把其余17完整业务单独删掉。要退役的是作为迁移期独立重复执行的门禁机制，最低限度契约及实际独立业务归还各路线唯一入口。

## 逐路线完整回放覆盖矩阵

缩写：G=默认原图门禁；S=shared_pc_business_replay；R=shared_pc_remaining_routes；D=shared_pc_daily_combo；C=shared_pc_scenarios；A=arena_raw_settlement_slice；H=community_original_channel。除明确标明单端的社区、PC局部反例，其余真实业务用PC、模拟器两端分别执行，不将后端政策差异合并。

| 路线/入口 | 实际场景、终态及业务风险 | 完整/局部链及实测秒 | 重叠与处理 |
|---|---|---:|---|
| 圣域 | 大厅→森林取企鹅/精灵之泉、真实领取弹窗、回大厅；每日跨路线排序另验 | S完整2=7.09；D含圣域实际段 | G原重复已退休，保留S双端完整，不再为尺寸另跑 |
| 企鹅购买 | 大厅→圣域/祭坛→最大数量→购买回执→收尾，不能误报50只 | G完整2=12.44 | 当前唯一完整，移入路线业务，不是删 |
| 装备制作 | 默认不整理、出售整理、显式none装配、真实10件记账 | S默认2=14.93、轻量装配1=0.01；G出售2=17.58 | 显式默认旧重复已退役。出售不同不可并掉 |
| 宠物 | 不购买 vs 购买用品、实际拖架/回执、免费领养/付费风险 | S不购2=9.83、G购买拖动2=13.59 | 两个参数真实不同。保留双端，G归路线 |
| 骑士团 | 有红点/无红点、实际请求支援/成员支持、满额切周任务、返回；PC局部零库存禁止误捐 | R完整2=19.20，G完整2=21.86，S局部4=4.67 | 前段与中间确认重复一部分，终点/入口证据不同。可研究真实guild/support入口契约+一完整链和独立满额分支，但不可只看helper删整套 |
| 世界首领 | 两场累计、管理辅助终态 vs 0/2次数耗尽+Back回厅 | S完整2=36.32；R另一终态2=36.04 | 阶段3已严证真实HOME剩余1次完成1战→0/2，末战67事件逐项相同、保留S双战；见52266909050和52269509128 |
| 远征 | 完整战斗结算、手动转自动一次、难度物理点、活动页切赛季空票、已在空票页接力收尾 | S完整2=7.07、手动2=6.72、局部4=1.08；G空票活动入口2=8.78；R接力2=5.79 | 空票两入场不同；接力已经短链，不能合成同一后端/场景 |
| 迷宫强化石 | 大厅全流程、队伍接力、地图身份缺失/错图双入口拒绝、已提交未回执、同行配额、地图手势/放弃回厅 | G完整2=40.75；S team接力2=29.53、付款失败2=13.36、地图标题8=16.46；R滚动缺证skip2=0.01 | 未回执已严证从真实SHOP接力；team接力仍必须验证不重入与真实回执；保留唯一大厅全链及安全反例。历史缺帧skip不冒充完成或速度收益 |
| 主线 | 普通战斗结果、新暗手动→自动战斗只等、失败页不能被自动控件覆盖、已停在完成页接力 | S完整2=13.61、暗手动2=9.79、负例2=0.76；R接力2=4.50 | 真实状态及业务结果不同，保留 |
| 重复刷图 | 正常战斗/再战回执，速战队伍切普通、两次轮次及重复点击保护 | S普通2=6.98、速战切换双轮2=7.82 | 起始业务、次数不同，保留 |
| 月塔 | 已选卡接力、活动页切赛季入塔，手动/快速战斗回执、征服终止 | S选卡2=7.19、活动入口手动/自动4=21.92；R已征服2=4.84 | 真实不同接力/战斗。可研究手动分支从真实team接力仍发battle-start，不能凭空跳战斗承诺或删除征服 |
| 月光剧场 | 免费观看领取、无票取消，不应误买金币票 | R免费2=10.90、无票2=7.35 | 既有G重复已退役，两个真实终态保留 |
| 竞技场 | 普通/速战、list/team/receipt起点、已承诺战斗与仅结果接力，胜负记账、资源购买负例，真实工厂 | A完整12=41.98；G list重复候选4=14.16；S普通team2=8.11；R仅结果接力2=4.32；A其他67=5.39 | P0先16→12完全同trace证明。S普通team与A普通team可能进一步重叠（不同等待帧数，须核对同一真实风险与完整输出）。R仅结果“未发起本战”胜0/负0与已承诺战斗不同，**不得并**；购买/冷却/付费旗子安全全部独立 |
| 刷书签 | 大厅、货架顶部、货架底部独立开局；0付费刷新仍翻货架、纯物理滑动、友情关闭、PC/模拟器专属取帧 | S完整6=12.62 | 大厅/顶部/底部控制真实不同，底部明确不应宣称已扫描顶部，保留 |
| 铁匠之路 | 挑战（自动战斗→胜利/升级）、背包满售卖、运行时长安全结束 | S挑战2=21.81；G售卖2=15.93 | 独立分支；原始图fixture已按需，纯匹配结果精确复用，不删业务 |
| 支线故事 | 次数已尽真实终点，剧情/卡片物理点、只读倒计时巡检 | R已耗尽2=3.88；独立side原图4=12.84；C倒计时6=17.82 | 倒计时生产显式禁止接力、从大厅走入且不授权开战；分钟/小时/到期后真实收尾不同。不能直接从虚假状态跑 |
| 活动剧情 | 手动选择、连续真实跳过、未确认推进≠宣称结束；活动战斗清除与剧情清除区分 | S完整2=5.81；独立原图2（并入上一行side原图） | 既有G重复已退役；保留不同终止 |
| 英雄合成 | 实际合成、空扫描、PC正常装配且未知安全停、徽章不明 | G合成2=13.89；R空2=7.27、PC装配1=0.12；C歧义1=0.04 | 不可逆分支独立，不能拿空扫描代替合成 |
| 社区 | 横屏启动、竖屏网错刷新、签到回执/任务、回横屏并返回；只支持当前双通道模拟器 | G完整1=5.01；G形状1=0.09；H独立局部8=0.14 | 真实完整与小型输入通道安全契约各自覆盖，保留 |
| 成就 | 大厅→领取→3个不同分类高亮→真实收尾；中途接力、奖励段 | C正常大厅2=4.38、实际原图完整含lobby/resume4=6.90、奖励段3=6.47 | P1候选正常大厅2与lobby2同业务，后者更强真实生产Runtime，需迁移独有两条导航日志并动态证实再去前者；resume/奖励段不删 |
| 每日编排/支线倒计时 | 成就→大厅检查→圣域→大厅→倒计时真OCR，提醒开关及异常段间图禁止下一路线 | D完整6=37.46、入口2=0.01；C倒计时6=17.82 | P1潜在：保留双端on完整真业务；off和bad_probe主要验证编排策略/禁止下一段，可研究生产实际短链与入口条件拆分。但需证明不模拟业务成功、真实失败和提示保留；绝不能直接去掉错误尺寸/不同收尾。 |
| 公共全局弹窗 | 40真实图×2后端，inspect只读、导航阻断、full/light与允许开战窗口、异常原图尺寸和竖屏 | 独立2重节点=40.10，几何1=0.05 | P0确定重复：navigation_is_blocked内部调用full+allowTrue，当前每图又独立重算同参数结果。透明观察实际调用并复用其已真实产出的结果断言，其它独立权限/full/light照常真实执行。见52271955157。 |

## 优先级与实施边界

1. **P0**：竞技场当前真工厂与原测试factory的四对等价先逐像素/实际Action/真实模板/业务结果审计，原12显式中的其余8也必须与生产factory实际等价，才可退休4 default list。公共弹窗的重复同图同参数识别仅观察真实调用，不缓存、不替换返回值、保留全部其余权限组合。均需实际A/B。
2. **P1**：成就两套同大厅流程审计，确保真实Runtime factory版本接住旧两条导航日志与三次不同点击。每日重复真实业务的编排条件试验：只在保留每端完整真实组合、段间坏帧不能触下一路、提醒off确实无巡检输入、提醒on真OCR后可独立证明时才收敛；不以跳过真识别或 fake RunResult 换秒数。
3. **P2**：骑士团不同入口/满额终点、月塔真实team/手动handoff、竞技场普通team旧重复等，先逐场景/真实后缀动态审计，仅实际相同部分收敛，不能取消双端或不可逆回执。迷宫已证失败从商店接力，不直接缩掉唯一完整大厅链或队伍接力风险。
4. **P3**：基础12契约可更名归档并合并重复的Runtime入口测试；实际成本不足0.3秒，不作为提速成绩。迁移门禁业务用例的唯一入口可归各路线文件并保留原图断言；文件移动本身不声称节省时间。

后续规则：新增路线/真实故障必须新覆盖其唯一风险；架构迁移临时门禁提前定义退役条件和节点映射；每路线/每backend维护完整消费链证据及独立负例，不为同一业务的多条门槛重复完整运行。没有等价动态证据的场景保持原样。任何实际验证不得通过少测、假图、跳过、放宽识别阈值、减少真实双端或变更生产行为取得性能。

## 原始逐函数实测附表


### tests/test_arena_raw_settlement_slice.py

79 节点，47.37秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_arena_list_preferences_preserve_choice` | 3 | 0.28 |
| `test_arena_team_preserves_business_decisions` | 10 | 0.20 |
| `test_candidate_tab_switch_uses_positive_active_tab_and_one_reference_point` | 8 | 0.11 |
| `test_candidate_weekly_receipt_needs_a_readable_list_with_no_red_dot` | 2 | 0.18 |
| `test_content_arena_list_never_spends_or_acts_on_unconfirmed_tab` | 12 | 0.33 |
| `test_content_arena_manual_battle_reports_auto_toggle_point` | 2 | 0.43 |
| `test_content_arena_quick_exhausted_team_falls_back_to_battle_start` | 2 | 0.05 |
| `test_original_arena_existing_battle_or_quick_settlement` | 12 | 41.98 |
| `test_original_arena_flag_offer_uses_confirmed_purchase_action` | 2 | 0.08 |
| `test_original_arena_free_offer_matches_reference_without_action` | 2 | 0.05 |
| `test_original_arena_paid_offer_is_never_a_free_offer` | 4 | 0.13 |
| `test_original_arena_quick_count_exhaustion_only_sends_native_cancel` | 2 | 0.04 |
| `test_original_arena_refresh_requires_new_roster_before_counting` | 10 | 3.30 |
| `test_original_arena_settlement_never_accepts_purchase_modal` | 6 | 0.14 |
| `test_production_arena_quick_entry_treats_flag_popup_as_team` | 2 | 0.09 |

### tests/test_community_original_channel.py

8 节点，0.14秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_both_channels_publish_original_frames_and_use_matching_coordinates` | 1 | 0.01 |
| `test_community_entry_does_not_guess_on_unrecognized_landscape` | 1 | 0.01 |
| `test_horizontal_entry_point_is_recomputed_after_orientation_round_trip` | 1 | 0.02 |
| `test_marked_wrong_format_and_untrusted_guard_result_fail_closed` | 1 | 0.01 |
| `test_orientation_change_invalidates_coordinates_until_a_new_valid_frame` | 1 | 0.01 |
| `test_orientation_probe_error_cannot_send_or_log_input` | 1 | 0.01 |
| `test_original_community_waits_for_web_entry_and_confirmed_return` | 1 | 0.08 |
| `test_unmarked_portrait_is_not_accepted_from_landscape_callback` | 1 | 0.01 |

### tests/test_default_raw_cutover_gate.py

33 节点，164.24秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_archived_route_completes_receipts_and_return_in_original_pixels` | 2 | 12.44 |
| `test_community_portrait_untouched_and_return_uses_plain_landscape` | 1 | 0.09 |
| `test_default_arena_battle_and_receipt_in_original_pixels` | 4 | 14.16 |
| `test_default_blacksmith_sale_in_original_pixels` | 2 | 15.93 |
| `test_default_community_runs_landscape_and_portrait_in_original_pixels` | 1 | 5.01 |
| `test_default_craft_sells_and_returns_in_original_pixels` | 2 | 17.58 |
| `test_default_expedition_from_activity_tab_in_original_pixels` | 2 | 8.78 |
| `test_default_hero_synthesis_receipt_in_original_pixels` | 2 | 13.89 |
| `test_default_knights_donation_route_in_original_pixels` | 2 | 21.86 |
| `test_default_labyrinth_purchase_scroll_and_return_in_original_pixels` | 2 | 40.75 |
| `test_default_landscape_publishes_unchanged_game_pixels` | 2 | 0.11 |
| `test_default_pet_shop_drag_and_receipt_in_original_pixels` | 2 | 13.59 |
| `test_game_runtime_does_not_import_archive_allocator` | 1 | 0.03 |
| `test_raw_battle_controls_cannot_enter_old_resize` | 1 | 0.01 |
| `test_runtime_rejects_points_outside_original_game` | 2 | 0.02 |
| `test_selectable_routes_have_original_frame_factories` | 1 | 0.00 |
| `test_top_edge_readers_use_only_game_pixels` | 2 | 0.02 |
| `test_unsupported_capture_option_never_reaches_live_runtime` | 2 | 0.01 |

### tests/test_global_popup_original_contracts.py

3 节点，40.15秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_actual_native_popup_decisions_and_permission_contract` | 2 | 40.10 |
| `test_popup_original_geometry_and_portrait_channel_fail_closed` | 1 | 0.05 |

### tests/test_shared_pc_business_replay.py

101 节点，264.61秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_activity_story_default_manual_start` | 2 | 5.81 |
| `test_arena_default_battle_to_result_receipt` | 2 | 8.11 |
| `test_blacksmith_original_route_keeps_sale_and_challenge_evidence` | 2 | 21.81 |
| `test_business_replay_blocked_by_missing_battle_progress_input` | 2 | 0.01 |
| `test_community_original_assembly` | 1 | 0.03 |
| `test_craft_equipment_default_ten_item_receipt_and_closeout` | 2 | 14.93 |
| `test_craft_explicit_default_options_match_assembly` | 1 | 0.01 |
| `test_expedition_battle_to_result_receipt` | 2 | 7.07 |
| `test_expedition_original_difficulty_receipt_matches_archived_screen` | 4 | 1.08 |
| `test_expedition_original_manually_started_battle_toggles_once` | 2 | 6.72 |
| `test_knights_donation_original_preserves_pc_receipts_and_stock_guard` | 4 | 4.67 |
| `test_labyrinth_default_entry_from_team_with_verified_title` | 2 | 29.53 |
| `test_labyrinth_default_entry_refuses_unconfirmed_map_title` | 8 | 16.46 |
| `test_labyrinth_original_purchase_scroll_and_return` | 2 | 13.36 |
| `test_pet_adoption_original_no_purchase_receipt_and_closeout` | 2 | 9.83 |
| `test_registered_route_assembly` | 34 | 1.02 |
| `test_repeat_battle_to_replay_receipt` | 2 | 6.98 |
| `test_repeat_original_quick_switch_and_two_receipts` | 2 | 7.82 |
| `test_route_rejected_before_opening_device_without_registered_factory` | 1 | 0.00 |
| `test_runtime_accepts_original_and_rejects_wrong_dimensions` | 2 | 0.08 |
| `test_sanctuary_default_claim_receipts_and_closeout` | 2 | 7.09 |
| `test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns` | 6 | 12.62 |
| `test_story_battle_to_reward_and_next_stage` | 2 | 13.61 |
| `test_story_original_dark_battle_to_reward_and_next_stage` | 2 | 9.79 |
| `test_story_original_dark_layout_does_not_override_failure` | 2 | 0.76 |
| `test_tower_original_from_activity_tab_to_fast_clear_receipt` | 4 | 21.92 |
| `test_tower_resume_selected_card_to_floor_receipt_and_closeout` | 2 | 7.19 |
| `test_world_boss_default_two_battles_receipt_and_closeout` | 2 | 36.32 |

### tests/test_shared_pc_daily_combo.py

8 节点，37.46秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_daily_original_assembly` | 2 | 0.01 |
| `test_real_daily_combo_waits_for_lobby_before_next_route` | 6 | 37.46 |

### tests/test_shared_pc_remaining_routes.py

23 节点，104.22秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_arena_default_result_confirmation_receipt` | 2 | 4.32 |
| `test_expedition_default_empty_posters_terminal` | 2 | 5.79 |
| `test_hero_synthesis_original_scan_and_receipt` | 2 | 7.27 |
| `test_hero_synthesis_pc_normal_entry_assembles_and_classifies_unknown` | 1 | 0.12 |
| `test_knights_donation_default_support_and_weekly_receipts` | 2 | 19.20 |
| `test_labyrinth_stone_default_real_purchase_and_giveup_receipt` | 2 | 0.01 |
| `test_moonlight_theater_default_free_ticket_watch_and_reward_receipt` | 2 | 10.90 |
| `test_moonlight_theater_default_no_ticket_cancel_and_closeout` | 2 | 7.35 |
| `test_side_story_default_exhausted_entry_terminal` | 2 | 3.88 |
| `test_story_default_resume_completion_receipt` | 2 | 4.50 |
| `test_tower_default_conquered_terminal` | 2 | 4.84 |
| `test_world_boss_default_two_battle_receipts` | 2 | 36.04 |

### tests/test_shared_pc_scenarios.py

16 节点，35.62秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_achievement_business_completion_offline_replay` | 4 | 6.90 |
| `test_achievement_normal_lobby_entry_business_completion` | 2 | 4.38 |
| `test_achievement_reward_segment` | 3 | 6.47 |
| `test_countdown_normal_entry_reads_and_returns_home` | 6 | 17.82 |
| `test_pc_hero_synthesis_reads_the_shared_badge_and_stops_on_ambiguity` | 1 | 0.04 |

### tests/test_side_activity_story_original.py

4 节点，12.84秒。

| 现役入口函数 | 节点 | 实测秒 |
|---|---:|---:|
| `test_activity_original_keeps_battle_clear_distinct_from_cutscene_clear` | 2 | 0.10 |
| `test_side_story_original_period_actions_keep_physical_targets` | 2 | 12.74 |
