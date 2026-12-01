# 支线故事

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

依次完成普通关卡、摩罗戈拉据点、哥布林据点、BOSS难度阶梯；也支持期次倒计时读取。

## 业务流程

![支线故事业务流程图](assets/side_story.svg)

[单独打开矢量图（可放大）](assets/side_story.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入支线故事"]) --> B["进入冒险地图"]
    B --> C["① 挑战普通关卡"]
    C --> D[["自动战斗流程"]]
    D --> E["战斗结算并查看下一关"]
    E -->|有下一关| R5(["返回 ①"])
    E -->|无下一关| F["返回关卡地图"]
    F --> G{"有通往下一张地图的传送门？"}
    G -->|是| H["进入下一张小地图"]
    H --> R9(["返回 ①"])
    G -->|否| I["② 查看据点挑战进度"]
    I -->|0处次数用完| J["摩罗戈拉据点"]
    I -->|1处次数用完| K["哥布林据点"]
    J --> L[["自动战斗流程"]]
    K --> L
    L --> M["返回关卡地图"]
    M --> R16(["返回 ②"])
    I -->|至少2处次数用完| N["③ 挑战BOSS各难度"]
    N --> O[["自动战斗流程"]]
    O --> P{"还有下一难度<br/>或挑战次数?"}
    P -->|是| R20(["返回 ③"])
    P -->|否| Q["退出BOSS关卡"]
    Q --> R[["返回大厅"]]
    R --> S(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[自动战斗流程](common.md#战斗监督) / [资源补充流程](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 图中的据点进度按地图上「入场限制 0/1」的气泡数量判断：0 个选摩罗戈拉，1 个选哥布林，至少 2 个选 BOSS；识别不到气泡按 0 个处理，并非独立核实每处据点已通关。体力不足时按公共资源补充设置处理。

体力不足按公共生命之叶预算处理；倒计时巡检不是推进关卡，另见[维护手册](../maintenance/side_story.md)。地图上已用入场次数是段位判断的重要依据；中途接续及无传送门的判断并不等于已经实机覆盖所有地图。

## 源码依据

- [games/epic7/side_story.py](../../games/epic7/side_story.py#L1370-L1468)
- [games/epic7/side_story.py](../../games/epic7/side_story.py#L1560-L1675)
- [games/epic7/side_story.py](../../games/epic7/side_story.py#L2067-L2385)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
