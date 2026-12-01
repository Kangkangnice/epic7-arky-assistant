# 迷宫强化石

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

进入指定迷宫寻找流浪商人，购买目标商品后退出；路线不打迷宫战斗。

## 业务流程

![迷宫强化石业务流程图](assets/labyrinth_stone.svg)

[单独打开矢量图（可放大）](assets/labyrinth_stone.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入迷宫"]) --> B["选择迷宫及队伍"]
    B --> C["进入迷宫并跳过剧情等提示"]
    C --> D{"① 已到流浪商人?"}
    D -->|否| E["向西移动或打开<br/>地图寻找出口"]
    E --> F{"能否继续前往商人？"}
    F -->|找到传送出口| G["确认传送"]
    G --> R7(["返回 ①"])
    F -->|遇到战斗或找不到路| H["放弃迷宫并退出"]
    D -->|是| I["② 打开商店"]
    I --> J{"有目标商品可买？"}
    J -->|有| K["选择商品并确认购买"]
    K --> R12(["返回 ②"])
    J -->|无，仍可查看| L["下滑查看商品"]
    L --> R14(["返回 ②"])
    J -->|已查看完| M["离开商店"]
    M --> H
    H --> N["确认退出迷宫"]
    N --> O[["返回大厅"]]
    O --> P(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 前往商人的具体寻路和传送规则保持现状；购买确认并非自动证明资源到账。

目标包括强化石、友情点数或书签。当前代码在确认购买动作生成时增加 purchased 计数（`bought`），与实际扣款/到账独立核对仍是待验事项；遇战斗直接放弃，不应理解为支持自动通关迷宫。

## 源码依据

- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L777-L889)
- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L892-L1244)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
