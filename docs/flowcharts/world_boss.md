# 世界首领战

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

每天按剩余次数出战，处理战斗奖励与可领取宝箱。

## 业务流程

![世界首领战业务流程图](assets/world_boss.svg)

[单独打开矢量图（可放大）](assets/world_boss.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入骑士团世界首领战"]) --> B["① 检查主页每周宝箱"]
    B --> C{"可领取宝箱?"}
    C -->|是| D["领取宝箱"]
    D --> R4(["返回 ①"])
    C -->|否| E{"还能选择队伍出战?"}
    E -->|否| Z[["公共回大厅"]]
    E -->|是| F["选择辅助队伍<br/>并配置队伍"]
    F --> G["开始战斗"]
    G --> H[["公共战斗监督"]]
    H --> I["进入结算及等级奖励"]
    I --> J["打开宝箱并确认结算"]
    J --> K{"达到本轮次数?"}
    K -->|否| R13(["返回 ①"])
    K -->|是| Z
    Z --> L(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

固定目标2次；主页已无次数时仍先检查宝箱。队伍配置与奖励均为该路线自身业务，不属于通用战斗结算。

## 源码依据

- [games/epic7/world_boss.py](../../games/epic7/world_boss.py#L1155-L1333)
- [games/epic7/world_boss.py](../../games/epic7/world_boss.py#L1576-L1625)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
