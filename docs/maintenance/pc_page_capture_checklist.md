# PC 端页面画面采集清单

> **采集用途限制**：按[跨端共享视觉契约](../decisions/0009-universal-vision-contract.md)，
> 运行时**禁止新增 PC 专用模板**。本清单只在「把已有覆盖图换成公共策略」时作对照使用，
> **不得再用于新增运行时素材**；这里采到的帧只能进离线回归语料，不进 `templates/**/pc/**`。
> 迁移安排见[跨端视觉迁移长期方案](../VISION_ROLLOUT.md)。

> 用途：把一条路线的页面一次停到位、一次抓完，提前判断哪些判据在 PC 上不过阈值。
>
> 本页产出的是**运行时识别素材的候选帧**。它只回答「这一页的这一帧能不能认出」，
> 不回答「这条路线在 PC 上能不能跑通」；路线兼容性要按
> [PC 客户端接入指南](../PC_TEMPLATE_MIGRATION.md) §3 验证转场与业务结果。
> 三类证据的边界见该指南 §1.3。

## 采集方式

1. **执行者抓取**（推荐）：把游戏停在目标页面，页面静止 1 秒即可，执行者运行抓帧脚本。
2. **自行截图**：存成 PNG 放到 `runtime_diagnostics/pc_pages/<路线>.<页面>.png`。
   必须是 1920×1080 客户区原图，不缩放、不整屏拉伸（见
   [PC 客户端接入指南](../PC_TEMPLATE_MIGRATION.md) §1.2）。

## 优先级

- **P0（先做）**：每条路线的**主流程页面** —— 决定这条路线能不能跑通。
- **P1（可后补）**：弹窗类（体力弹窗、奖励弹窗、购买确认……）—— 运行中会自己出现，
  不强求先采；哪次跑的时候存到了就用哪次的。
- **P2（最后）**：需要**消耗资源**才能到的页面（战斗中、结算页）—— 只有真打一场才有。

---

## 一、所有路线共用的导航页（P0）

这些是所有路线进门之前都要认的，先采最划算。

| 页面 | 说明 |
|---|---|
| `lobby` | 大厅（首页） |
| `quick_menu` | 快捷菜单（点右上角展开） |
| `battle_menu` | 战斗菜单 |
| `battle_other_menu` | 战斗菜单·其它标签页 |
| `season_menu` | 赛季菜单 |
| `story_ready` | 主线入口 |
| `arena_mode` | 竞技场模式选择 |
| `arena_ready` | 竞技场入口（对手列表） |
| `expedition_home` | 远征主页 |
| `tower_home` | 月塔主页 |
| `shop_refresh` | 秘密商店 |
| `knights_home` | 骑士团主页 |
| `worldboss_home` | 世界首领战主页 |
| `sanctuary_home` | 圣域主页 |
| `hero_list` | 英雄列表 |
| `hero_equipment` | 英雄装备子页 |
| `activity_menu` | 活动页 |
| `web_activity_list` | 网页活动列表 |
| `fodder_episode_detail` | 支线详情 |

## 二、竞技场（12 页）

| 页面 | 关键判据 | 优先 | 状态 |
|---|---|---|---|
| `arena.list` 对手列表（未选对手） | `list_ready` | P0 | ✅ 已有 |
| `arena.npc_list` NPC 对战页签（标题「NPC交战对手」） | `arena_npc_title` | P0 | ❌ 缺（2026-11-21 登记：PC 无专属图，沿用模拟器图，能否过阈未验证；认不出时按玩家对战记账） |
| `arena.selected` 已选中对手（挑战按钮亮） | `challenge` | P0 | ✅ 已有 |
| `arena.team` 队伍选择（战斗开始） | `battle_start`；快速战斗按钮 + 切换控件 | P0 | ✅ 已有（快速按钮走文字兜底，2026-12-08 离线帧 0.9141 过阈） |
| `arena.quick_wait` 快速战斗等待过场 | 无模板：上边框 + 火焰双判据 | P2 | ❌ 缺（PC 未采；模拟器 2026-12-09 已有实测帧。运行判据为「上边框 + 火焰」双判据，模板已删除；等待页背景是压暗的列表，判定须先于对手列表。PC 帧到位后需复核几何/颜色判据是否可直接共用） |
| `arena.quick_result` 快速结算 | 绿色「确认」键 + 胜利/失败横幅 | P1 | ❌ 缺（PC 未采；模拟器已有 confirm / victory / defeat 三张模板；普通结算的 `confirm` 区域认不到快速结算） |
| `arena.quick_battle_exhausted` 快速战斗次数用尽购买弹窗 | 弹窗标题 + 「取消」双锚点（+「+」角标与暗闪电互斥） | P1 | ❌ 缺（PC 未采；模拟器 2026-12-09 已加 `arena_quick_count_title/cancel` 与 `arena_quick_exhausted_badge`。⚠️ 无专有锚点时底页「战斗开始」透过遮罩仍判成队伍页，`ticket_purchase_button` 在该弹窗上 0.9123 逼近 0.92 阈值；未认出不点、按未知画面停止） |
| `arena.battle` 战斗中（自动开着） | `auto_off` | P2 | ❌ 缺 |
| `arena.result` 结算页 | `confirm` | P2 | ❌ 缺 |
| `arena.rank_promotion` 段位晋升弹窗 | `rank_confirm` / 箭头 | P1 | ✅ 已有（2026-11-03 从 PC 实拍帧裁 `templates/pc/rank_confirm.png`） |
| `arena.friendship_ticket_offer` 友情门票弹窗 | 双锚点 | P1 | ✅ 已有（2026-11-02 采，`templates/pc/` 两张） |
| `arena.refresh_confirmation` 刷新确认 | 三锚点 | P1 | ❌ 缺 |

## 三、主线（9 页）

| 页面 | 关键判据 | 优先 |
|---|---|---|
| `story.stage` 关卡页 | `start_mission` | P0 |
| `story.team` 选择队伍 | `select_team` | P0 |
| `story.battle` 战斗中（自动开着） | `auto_on` | P2 |
| `story.results` 结算 | `results_confirm` | P2 |
| `story.complete` 通关 | `complete` | P2 |
| `story.next_stage` 下一关 | `next_stage` | P1 |
| `story.skip_confirm` 跳过剧情确认 | `skip_confirm` | P1 |
| `story.stamina` 体力弹窗 | `stamina_popup` | P1 |

## 四、远征（10 页）

`expedition.home` `expedition.posters` `expedition.difficulty` `expedition.prepare`
`expedition.team` —— 这 5 页 P0（不消耗就能停到）；
`expedition.battle` `expedition.result` —— P2（要打一场）；
`expedition.public_recruit` `expedition.campfire` —— P1。

## 五、英雄合成（4 页）

`hero.list`（P0）· `hero.detail`（P0）· `hero.synthesis_result`（P1）·
`hero.transmit_result`（P1，需消耗一次传送）。

## 六、骑士团捐赠（7 页）

`knights_donation.guild_home` `knights_donation.weekly_tasks` `knights_donation.activity_panel`
—— P0；其余 4 个弹窗类（奖励 / 请求 / 支援确认 / 资源支援）—— P1。

## 七、迷宫强化石（17 页）

`labyrinth_stone.lobby` `labyrinth_stone.battle_menu` `labyrinth_stone.labyrinth_list`
`labyrinth_stone.labyrinth_detail` `labyrinth_stone.team` `labyrinth_stone.map`
—— P0；`labyrinth_stone.battle` `labyrinth_stone.room` `labyrinth_stone.merchant_room`
—— P2（进场后才有）；其余弹窗/商店类 —— P1。

## 八、月光剧场（9 页）

`moonlight.entry` `moonlight.list` `moonlight.episode` —— P0；
`moonlight.story` `moonlight.clear` —— P2；购买 / 使用券 / 引导 / 奖励 —— P1。

## 九、圣域（3 页）

`sanctuary.home`（P0）· `sanctuary.forest`（P0）· `sanctuary.claim_popup`（P1）。

## 十、刷书签（3 页）

`shop_refresh.shop`（P0）· `shop_refresh.purchase_confirm`（P1）·
`shop_refresh.refresh_confirm`（P1）。

## 十一、活动小游戏（4 页）

`survivor.weapon_card`（P0，进游戏前选卡页）· `survivor.battle`（P2）·
`survivor.result`（P2）· `survivor.level_up`（P1）。

## 十二、月塔（7 页）

`tower.home` `tower.floor_list` `tower.team` `tower.season` —— P0；
`tower.card` `tower.result` —— P2；`tower.conquered` —— P1（打满才出现）。

## 十三、世界首领战（6 页）✅ 2026-11-03 已通

`world_boss.knights_home` ✅ `world_boss.home` ✅ `world_boss.team_select` ✅
`world_boss.team_config` ✅ —— P0；`world_boss.result` ✅ `world_boss.level_reward` ✅ —— P1/P2。

**没有走本清单设想的「口径兜底」路线**，改为直接补七张 `templates/world_boss/pc/` 同名图。
原因是同页存在**图形锚点**（骷髅盾牌入口 `worldboss_entry`）在 PC 上 0.9936~
0.9940 纹丝不动，说明差异只集中在字形栅格化；而低通口径会把跨页分一并抬高约 0.2
（`result_title` 在奖励弹窗上 0.7103→0.9305），拿余量换分数不划算。
完整对照与决策依据见 `docs/PC_TEMPLATE_MIGRATION.md` §2.5。

补的七张：`knights_title` / `select_team_button` / `team_select_title` /
`team_config_auto` / `battle_skip` / `result_title` / `level_reward_title`。
实跑验证：导航链一次通过（0.994 / 0.976），接力落点可用，战斗可识别并点掉「跳过」，
结算与奖励弹窗均可判页；当日 2/2 次数用完后**干净收场回大厅**。

---

## 采完之后会发生什么

1. 逐页体检，列出「原样不过阈、换比对口径能救」的判据；
2. 对每颗候选复查对应的正例和最相似的反例，并跑全库夹具比对，确保模拟器判定没有翻转；
3. 把这一批名字一次性加进 `core/matcher.SMOOTH_FALLBACK_ANCHORS`，跑全量测试；
4. 之后这条路线在 PC 上不再需要逐颗补图。

## 十四、主线补星（2026-11-09 立项，11-10 跑通闭环）

`story_star.episode`「选取Episode」面板（P0，⚠️ 标题有两套 PC 渲染，见手册）·
`story_star.stage_list` 小节列表（P0）· `story_star.prepare` 选择辅助 / 队伍（P0，复用主线图）·
`story_star.results` CLEAR / 结算 / 完成故事（P2，11-10 已真机采到）·
`story_star.battle` 战斗中（P2，复用主线判据；11-10 另补一张**本路线专用**的
右上角 HUD 锚图 `battle_hud.png`，白掩膜 + 尺寸扫描，**共享判据一行未改**）。

⚠️ 这条路线**只做了 PC 素材**；11-10 真机连续 4 关跑通「打完 → 结算 → 回列表 →
继续」，但六章扫完收工未跑到。逐页判据、分数与失败记录见
[`story_star.md`](story_star.md) 与 PC 接入指南 §1 第 2 条。

合计（**2026-11-06 的采集快照，不是现行名单**）：当时 12 条路线、98 个页面，
其中 P0（不消耗资源就能停到）约 45 页。**现行路线与 PC 放行名单看 [STATUS.md](../STATUS.md)**。
