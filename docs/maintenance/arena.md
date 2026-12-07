# 竞技场

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

按设置进行竞技场对战，自动领取奖励、筛选对手、补充旗帜并统计战绩。

<a id="页面链路"></a>
<a id="友情点购旗分支"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/arena.svg)

[放大查看](../flowcharts/assets/arena.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
flowchart TD
    A(["进入竞技场"]) --> B["领取可领的<br/>每周排名奖励"]
    B --> C["领取对战奖励<br/>按设置选择对战类型"]
    C --> D["筛选对手"]
    D --> E{"有符合条件<br/>的对手？"}
    E -->|有| F["选择对手"]
    E -->|无| G{"无合适对手<br/>次数已达上限？"}
    G -->|是| H{"等待是否超时？"}
    H -->|是| H3(["等待超时<br/>停止本次任务"])
    H -->|否| D
    G -->|否| I["刷新对手"]
    I --> J{"刷新结果？"}
    J -->|成功| D
    J -->|刷新失败| K(["刷新失败<br/>停止本次任务"])
    J -->|达到名单上限| H2(["无合适对手<br/>提前结束任务"])
    F --> T["挑战对手<br/>准备战斗"]
    T --> U{"旗帜不足？"}
    U -->|否| W[["自动战斗流程"]]
    U -->|是| P[["资源补充流程"]]
    P -->|补充成功| T
    P -->|无法继续| X(["按补充结果结束"])
    W --> M["战斗结算<br/>记录战绩"]
    M --> N["返回对手列表<br/>累计完成场次"]
    N --> O{"达到设定场次？"}
    O -->|否| D
    O -->|是| Q[["汇总战绩<br/>返回大厅"]]
    Q --> Z(["结束"])
```

</details>

#### 资源补充流程

![业务流程图](../flowcharts/assets/arena-2.svg)

[放大查看](../flowcharts/assets/arena-2.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
flowchart TD
    A(["需要补充旗帜"]) --> B{"可以补充资源？"}
    B -->|是| C["补充资源"]
    B -->|否| D(["无法补充<br/>尝试取消后回大厅"])
    C --> E{"确认补充成功？"}
    E -->|是| F(["补充成功<br/>返回队伍页"])
    E -->|结果不明| X(["补充结果不明<br/>原地停止全部任务"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 对战类型可选玩家或 NPC；默认玩家。切换失败时按当前对战类型继续。每周排名奖励按设置选择（默认天空石，也可选神秘奖牌），每周对战奖励在选敌前领取。
- 玩家对战先排除避战名单，再按优先名单命中数和积分偏好排序；未命中优先名单仍可挑战。名单冲突按设置处理（默认避战），NPC 对战不套用玩家名单。积分无法读取时按现有回退规则选择。
- 找不到合适对手就刷新，刷新后重新筛选；刷一批查一批，不因某一批失败就收手。金币模式最多 6 批（免费首批 + 金币 5 批），金币花满后不再点刷新去试探免费；免费模式下第二批会弹出金币框，此时不点、不花金币，按业务空态收工。批次用尽仍无对手是正常结果（`NoEligibleOpponent` 或 `FreeRefreshCooling`，退出码 2），不是刷新失败；真正的刷新失败指超时、画面长时间无变化、确认框点不掉这类判据故障。
- 旗帜不足时按设置补充资源：友情点购买为 100 友情点换 5 旗；天空石购旗和金币刷新当前暂不支持。补充成功回队伍页继续开战，结果不明时原地停止全部任务。
- 遇到快速战斗先切回普通战斗，再按当前页面继续；若游戏已经进入战斗，则接手该场战斗，不重复开战。
- 确认回到对手列表才累计场次，分别统计胜、负、未知；达到设定场次或资源类提前结束后保留战绩，正常收尾回大厅。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 入口模板按稳定字形及活动标记之外区域识别，候选组必需；导航层恢复非对战页签，依据每周对战奖励标题与列表锚点缺席，限定次数后停。Runner 每轮仅尝试一次玩家/NPC 页签切换，fallback 禁用玩家偏好。
- 全局排名弹窗采用标题与关闭点双锚；选择奖励先选卡再领，按授权选项，不退回另一奖励。周对战奖励以标题定位、红点判可领，确认连续两帧红点消失且标题可读、网络遮罩不存在；不可重发领取。相关 ROI、像素阈值和偏移以 evidence/arena.py 的现行常量为准。
- 选敌三态判定与积分 OCR 分离，缺数为 None，积分只排序不替代可挑战性。英雄头像采用 ORB + RANSAC，good≥40、内点≥30、第二名 good≤第一名/3、中心区域相关≥0.80；只载入配置目标，同帧缓存。弱证据拒认，四个头像均未识别按普通组处理并记录缺图。图鉴维护见 [英雄数据](hero_roster.md)。
- 刷新确认弹窗在场时屏蔽底层列表判据；免费报价须确认，刷新后 has_safe_opponent 同时应用可挑战性及名单。判定只在**画面落定之后**做（连续两帧没有可辨认变化，一次落定只下一个结论）：翻牌动画中的帧英雄立绘尚未画完，认不出的头像按 judge_row 第 3 条不计入任何一边，逐帧判会把名单静默放宽。等待窗口按批数推导（`ArenaRunner._REFRESH_BATCH_SECONDS` 与 `_refresh_window_seconds()`），不写固定总时限 —— 2026-12-07 22:15:37 的报错就是 40 秒窗口只装下 4 批。`NoEligibleOpponent` 与 `FreeRefreshCooling` 在 `ArenaRunner.run()` 的刷新分支就地收成 resource_exhausted（退出码 2、无失败诊断）；放任它们冒到 `main._run_route` 会掉进 `except BaseException`，被记成「异常收尾」的失败。
- 快速战斗切换使用独立动作 switch-to-normal-battle；来源须仍为 QUICK，目标为普通开战可见或已进入战斗。切换不授权开战确认；只有实际 battle-start 输入才开启授权，并在监督返回后关闭。接力或切换直接进入局内时只监督。
- 自动战斗由共享监督接手。战绩以 VICTORY/DEFEAT 为主，识别不出最多读三帧后单列未知并存诊断；接力无法确认来源时不猜玩家/NPC。每局正常结算不落全屏图。

<a id="危险边界"></a>
### 安全约束

- 购旗必须确认前景弹窗、所选报价及购买键；提交仅一次，弹窗未退出即使底页可见也不算成功。回执或取图超时抛 PurchaseReceiptUnclear，保存最后可靠画面，不回大厅、不执行后续任务、不巡检。
- 禁止默认改成自动择优选奖；天空石购旗/金币刷新缺报价模板，未补齐报价与授权实机证据前不放行。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

正常对战、购旗及回大厅的证据范围查 [安全矩阵](../SAFETY_MATRIX.md#竞技场桌面实机复核)；明确拒绝、资源直接对账、周奖遮罩及名单达限出口仍需复验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/arena.py](../../games/epic7/arena.py) · [games/epic7/arena_points.py](../../games/epic7/arena_points.py) · [games/epic7/evidence/arena.py](../../games/epic7/evidence/arena.py) · [games/epic7/global_popups.py](../../games/epic7/global_popups.py) · [games/epic7/hero_match.py](../../games/epic7/hero_match.py) · [games/epic7/transactional_runner_base.py](../../games/epic7/transactional_runner_base.py) · [tests/test_arena_evidence_guards.py](../../tests/test_arena_evidence_guards.py) · [tests/test_arena_hero_lists.py](../../tests/test_arena_hero_lists.py) · [tests/test_arena_outcome.py](../../tests/test_arena_outcome.py) · [tests/test_arena_points.py](../../tests/test_arena_points.py) · [tests/test_arena_purchase_capture_timeout.py](../../tests/test_arena_purchase_capture_timeout.py) · [tests/test_arena_purchase_popup.py](../../tests/test_arena_purchase_popup.py) · [tests/test_arena_resume.py](../../tests/test_arena_resume.py) · [tests/test_arena_runner.py](../../tests/test_arena_runner.py) · [tests/test_navigation.py](../../tests/test_navigation.py)

- [现行维护契约](../maintenance/arena.md)

