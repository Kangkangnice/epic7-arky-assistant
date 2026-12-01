# 游戏业务流程图

[使用手册](../USER_GUIDE.md) · [现状速查](../STATUS.md) · [项目文档索引](../README.md)

面向玩家与业务评审，按任务中心分组。图以已实现的主要业务分支为依据，省略视觉模板、坐标、等待时长等实现细节；双框表示引用共享业务环节。每个图的源码链接用于追查，现有维护手册继续负责完整技术契约。异常处理只画影响资源、任务结束和后续编排的主要分支。

**审阅基线**：[ `638bea9` ](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a)。本批是业务流程首轮静态梳理，不是完整逐行审计或实机通过证明。细分分支以代码为准，待确认事项不得当作已实现行为。后续业务代码变动时同步更新对应图与基线。

- [公共业务流程](common.md)
- [首轮审阅发现与待确认](review.md)

## 每日

- [竞技场](arena.md)
- [刷书签](shop_refresh.md)
- [社区签到（国服）](community.md)
- [世界首领战](world_boss.md)
- [骑士团捐赠](knights_donation.md)
- [迷宫强化石](labyrinth_stone.md)
- [圣域收菜](sanctuary.md)
- [成就领取](achievement.md)
- [宠物领养](pet_adoption.md)

## 按需

- [主线](story.md)
- [狗粮](fodder.md)
- [支线故事](side_story.md)
- [英雄合成](hero_synthesis.md)
- [月光剧场](moonlight_theater.md)
- [企鹅购买](penguin_purchase.md)
- [装备制作](craft_equipment.md)
- [主线补星（暂缓）](story_star.md)

## 赛季

- [远征](expedition.md)
- [月塔](tower.md)

## 活动

- [活动小游戏（已结束）](survivor.md)
- [活动剧情](activity_story.md)

## 图形阅读与维护

默认展示固定排版 SVG：绿色为起止、蓝色为操作及公共流程、黄色为判断、红色为异常停止；循环和分支汇合优先沿直角箭头直接连接。只有线路过长、转折过多或产生交叉时才保留接续：圆圈数字表示循环返回；虚线框「接续：…」使用实际业务名称，不再使用 B1/B2 等跳转编号。点开矢量图可放大查看。复杂分支按纵向分段排版，接续点可能在同一图的上方或下方。

每张图下方保留 Mermaid 源码。更新业务图后，在仓库根目录执行 `node docs/flowcharts/render.mjs` 重新生成 SVG（需要支持 `Intl.Segmenter` 的 Node.js，例如 Node.js 22，无第三方依赖）。`node docs/flowcharts/render.mjs --check` 校验已提交 SVG 是否与源码一致。生成器检查全部节点、边、画布边界、节点重叠和连线穿框或遮挡标签；提交前仍应检查实际显示。当前生成器只支持本目录所用的 Mermaid TD 子集，Mermaid 源码中的循环使用编号接续点；生成器比较不同主线和短收尾展开策略，优先还原清晰的直角回线和分支汇合线。新增线路不得穿越节点、标签或其他线；路径长度和弯折设有上限，宁可保留必要接续也不生成难读的绕线，遇到不支持的语法应停止而非静默省略。
