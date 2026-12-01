# 世界首领战

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

每天按剩余次数出战，处理战斗奖励与可领取宝箱。

## 业务流程

![世界首领战业务流程图](assets/world_boss.svg)

[单独打开矢量图（可放大）](assets/world_boss.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入骑士团世界首领战"]) --> B["① 检查每周宝箱"]
    B --> C{"可领取宝箱?"}
    C -->|是| D["领取宝箱"]
    D --> R4(["返回 ①"])
    C -->|否| E{"还有出战次数且可以挑战？"}
    E -->|否| Z[["返回大厅"]]
    E -->|是| F["组成战斗队伍"]
    F --> G["开始战斗"]
    G --> H[["自动战斗流程"]]
    H --> I["战斗结算"]
    I --> J["领取奖励并确认结算"]
    J --> K{"达到设定场次？"}
    K -->|否| R13(["返回 ①"])
    K -->|是| Z
    Z --> L(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[自动战斗流程](common.md#战斗监督) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 辅助队伍页进入「组成战斗队伍」；队伍未配置时自动配置，再开始战斗。可领取的等级奖励宝箱全部打开。

固定目标2次；主页已无次数时仍先检查宝箱。队伍配置与奖励均为该路线自身业务，不属于通用战斗结算。

## 源码依据

- [games/epic7/world_boss.py](../../games/epic7/world_boss.py#L1155-L1333)
- [games/epic7/world_boss.py](../../games/epic7/world_boss.py#L1576-L1625)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
