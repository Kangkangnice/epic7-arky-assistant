# 游戏业务流程图

[使用手册](../USER_GUIDE.md) · [现状速查](../STATUS.md) · [项目文档索引](../README.md)

按任务中心分组。每项链接直达路线手册的「游戏逻辑」；开发者继续阅读同一手册的「技术开发」。本页仅作索引和绘图规范，不另存路线业务内容。

- [公共业务流程](common.md)
- [GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)

## 每日

- [竞技场](../maintenance/arena.md#一游戏逻辑)
- [刷书签](../maintenance/shop_refresh.md#一游戏逻辑)
- [社区签到（国服）](../maintenance/community_checkin.md#一游戏逻辑)
- [世界首领战](../maintenance/world_boss.md#一游戏逻辑)
- [骑士团捐赠](../maintenance/knights_donation.md#一游戏逻辑)
- [迷宫强化石](../maintenance/labyrinth_stone.md#一游戏逻辑)
- [圣域收菜](../maintenance/sanctuary.md#一游戏逻辑)
- [成就领取](../maintenance/achievement.md#一游戏逻辑)
- [宠物领养](../maintenance/pet_adoption.md#一游戏逻辑)

## 按需

- [主线](../maintenance/story.md#一游戏逻辑)
- [支线故事](../maintenance/side_story.md#一游戏逻辑)
- [英雄合成](../maintenance/hero_synthesis.md#一游戏逻辑)
- [月光剧场](../maintenance/moonlight_theater.md#一游戏逻辑)
- [企鹅购买](../maintenance/penguin_purchase.md#一游戏逻辑)
- [装备制作](../maintenance/craft_equipment.md#一游戏逻辑)
- [主线补星（暂缓）](../maintenance/story_star.md#一游戏逻辑)

## 赛季

- [远征](../maintenance/expedition.md#一游戏逻辑)
- [月塔](../maintenance/tower.md#一游戏逻辑)

## 单独

- [重复刷图](../maintenance/repeat.md#一游戏逻辑)

- [活动小游戏（已结束）](../maintenance/survivor.md#一游戏逻辑)
- [活动剧情](../maintenance/activity_story.md#一游戏逻辑)
- [铁匠之路](../maintenance/blacksmith.md#一游戏逻辑)

## 图形阅读与维护

默认展示固定排版 SVG：绿色为起止、蓝色为操作及公共流程、黄色为判断、红色为异常停止；循环和分支汇合优先沿直角箭头直接连接。只有线路过长、转折过多或产生交叉时才保留接续：圆圈数字表示循环返回；虚线框「接续：…」使用实际业务名称，不再使用 B1/B2 等跳转编号。点开矢量图可放大查看。复杂分支按纵向分段排版，接续点可能在同一图的上方或下方。

Mermaid 源码折叠在各路线手册的流程图下，公共流程源码在 common.md；SVG 集中存放于 assets/。更新业务图后，在仓库根目录执行 `node docs/flowcharts/render.mjs` 重新生成 SVG（需要支持 `Intl.Segmenter` 的 Node.js，例如 Node.js 22，无第三方依赖）。`node docs/flowcharts/render.mjs --check` 校验已提交 SVG 是否与源码一致。生成器检查全部节点、边、画布边界、节点重叠和连线穿框或遮挡标签；提交前仍应检查实际显示。当前生成器只支持路线手册及公共流程所用的 Mermaid TD 子集，Mermaid 源码中的循环使用编号接续点；生成器比较不同主线和短收尾展开策略，优先还原清晰的直角回线和分支汇合线。新增线路不得穿越节点、标签或其他线；路径长度和弯折设有上限，宁可保留必要接续也不生成难读的绕线，遇到不支持的语法应停止而非静默省略。

## 业务优先的验收门槛

流程图以当前游戏代码为准；逐条核对触发条件、成功后的下一节点、失败与正常停止、循环目标、资源消耗和次数记账，再安排版面。禁止为减少节点、接续符或交叉线改变业务含义。自动生成检查只能证明结构及几何一致性，不能代替源码语义审计。当前流程图表达主要业务分支，已验证范围以 STATUS 和实际证据为准，具体问题通过 Issue 跟踪，不将静态整理视为实机验收。各路线主图及子图统一使用生成器支持的编号接续语法，修改节点或连接后同步生成对应 SVG。

## 面向玩家的文案规范

图内讲逻辑，图外讲规则。节点用简洁的游戏任务语言，保留关键操作、条件、成功与失败去向、循环和结束条件；同类操作有多种资源或选项时用「资源补充」「按设置选择」等业务概念，具体资源种类、价格、数量、顺序、次数上限及例外在图下说明。固定资源或独有的游戏条件只有在影响理解时才直接写入图中。不得为简化文字改变原有判断条件、分支关系或返回位置。历史修改由 Git / PR 记录；现行手册只保留仍适用的结论。
