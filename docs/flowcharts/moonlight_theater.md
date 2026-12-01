# 月光剧场

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

遍历剧场分集，免费观览或使用已持有门票，不花金币购买门票。

## 业务流程

![月光剧场业务流程图](assets/moonlight_theater.svg)

[单独打开矢量图（可放大）](assets/moonlight_theater.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入月光剧场"]) --> B["① 选择剧场及分集"]
    B --> C{"本集有奖励可领?"}
    C -->|是| D["领取奖励"]
    D --> R4(["返回 ①"])
    C -->|否| E{"本集已完成?"}
    E -->|是| F["跳过已完成分集"]
    E -->|否| G["选择观览"]
    G --> H{"出现门票弹窗?"}
    H -->|免费或直接观览| I["观看剧情"]
    H -->|可使用已有门票| J["使用门票"]
    J --> I
    H -->|需要买票或无法使用| K["取消观览该集"]
    I --> L{"有战斗?"}
    L -->|是| M[["自动战斗流程"]]
    M --> N["结算及领取奖励"]
    L -->|否| N
    N --> R17(["返回 ①"])
    F --> O{"还有可观看的分集？"}
    K --> O
    O -->|有| R20(["返回 ①"])
    O -->|无| P[["返回大厅"]]
    P --> Q(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[自动战斗流程](common.md#战斗监督) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 进入观览时处理游戏指南；需门票且已有可用门票时才使用，要求额外购买时取消该集并按现有规则处理后续分集。

已完成分集跳过；剧情以推进字幕为主，不假定所有剧情都可一键跳过。金币购票明确取消。

## 源码依据

- [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py#L821-L957)
- [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py#L961-L1155)
- [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py#L1447-L1456)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
