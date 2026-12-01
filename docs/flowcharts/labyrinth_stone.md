# 迷宫强化石

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

进入指定迷宫寻找流浪商人，购买目标商品后退出；路线不打迷宫战斗。

## 业务流程

```mermaid
flowchart TD
    A([进入迷宫]) --> B[选择指定迷宫区域及队伍]
    B --> C[进入房间并处理剧情]
    C --> D{已到流浪商人?}
    D -->|否| E[向西移动或打开地图寻找出口]
    E --> F{能安全继续?}
    F -->|找到传送出口| G[确认传送]
    G --> D
    F -->|遇到战斗或找不到路| H[放弃迷宫并退出]
    D -->|是| I[打开商店]
    I --> J{有可购买的目标商品?}
    J -->|有| K[选择商品并确认购买]
    K --> I
    J -->|无且可继续浏览| L[滑动商店]
    L --> I
    J -->|扫描结束| M[离开商店]
    M --> H
    H --> N[确认脱离迷宫]
    N --> O[[公共回大厅]]
    O --> P([结束])
```

公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

目标包括强化石、友情点数或书签。当前代码在确认购买动作生成时增加 purchased 计数（`bought`），与实际扣款/到账独立核对仍是待验事项；遇战斗直接放弃，不应理解为支持自动通关迷宫。

## 源码依据

- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L777-L889)
- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L892-L1244)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
