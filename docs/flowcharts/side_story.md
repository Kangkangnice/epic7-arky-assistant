# 支线故事

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

依次完成普通关卡、摩罗戈拉据点、哥布林据点、BOSS难度阶梯；也支持期次倒计时读取。

## 业务流程

![支线故事业务流程图](assets/side_story.svg)

[单独打开矢量图（可放大）](assets/side_story.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入普通支线故事期次"]) --> B["进入冒险地图"]
    B --> C["① 普通关卡推进"]
    C --> D[["公共战斗监督"]]
    D --> E["处理结算并检查下一关"]
    E -->|有下一关| R5(["返回 ①"])
    E -->|无下一关| F["离开场景回地图"]
    F --> G{"存在跨图传送门?"}
    G -->|是| H["进入下一张小地图"]
    H --> R9(["返回 ①"])
    G -->|否| I["② 按地图已用入<br/>场次数确定下一段"]
    I -->|0个| J["摩罗戈拉据点"]
    I -->|1个| K["哥布林据点"]
    J --> L[["公共战斗监督"]]
    K --> L
    L --> M["据点结束后离开回地图"]
    M --> R16(["返回 ②"])
    I -->|至少2个| N["③ 进入<br/>BOSS难度阶梯"]
    N --> O[["公共战斗监督"]]
    O --> P{"还有下一难度<br/>或挑战次数?"}
    P -->|是| R20(["返回 ③"])
    P -->|否| Q["退出BOSS<br/>场景并回地图"]
    Q --> R[["公共回大厅"]]
    R --> S(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [生命之叶补充](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

体力不足按公共生命之叶预算处理；倒计时巡检不是推进关卡，另见[维护手册](../maintenance/side_story.md)。地图上已用入场次数是段位判断的重要依据；中途接续及无传送门的判断并不等于已经实机覆盖所有地图。

## 源码依据

- [games/epic7/side_story.py](../../games/epic7/side_story.py#L1370-L1468)
- [games/epic7/side_story.py](../../games/epic7/side_story.py#L1560-L1675)
- [games/epic7/side_story.py](../../games/epic7/side_story.py#L2067-L2385)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
