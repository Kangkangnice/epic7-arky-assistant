# 迷宫强化石

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

进入指定迷宫寻找流浪商人，购买目标商品后退出；路线不打迷宫战斗。

## 业务流程

![迷宫强化石业务流程图](assets/labyrinth_stone.svg)

[单独打开矢量图（可放大）](assets/labyrinth_stone.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入迷宫"]) --> B["选择指定迷宫<br/>区域及队伍"]
    B --> C["进入房间并处理剧情"]
    C --> D{"① 已到流浪商人?"}
    D -->|否| E["向西移动或打开<br/>地图寻找出口"]
    E --> F{"能安全继续?"}
    F -->|找到传送出口| G["确认传送"]
    G --> R7(["返回 ①"])
    F -->|遇到战斗或找不到路| H["放弃迷宫并退出"]
    D -->|是| I["② 打开商店"]
    I --> J{"有可购买的目标商品?"}
    J -->|有| K["选择商品并确认购买"]
    K --> R12(["返回 ②"])
    J -->|无且可继续浏览| L["滑动商店"]
    L --> R14(["返回 ②"])
    J -->|扫描结束| M["离开商店"]
    M --> H
    H --> N["确认脱离迷宫"]
    N --> O[["公共回大厅"]]
    O --> P(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

目标包括强化石、友情点数或书签。当前代码在确认购买动作生成时增加 purchased 计数（`bought`），与实际扣款/到账独立核对仍是待验事项；遇战斗直接放弃，不应理解为支持自动通关迷宫。

## 源码依据

- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L777-L889)
- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L892-L1244)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
