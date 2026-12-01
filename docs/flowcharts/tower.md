# 月塔

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

按当前月塔阶段从可挑战楼层推进，装置选择固定中间一张。

## 业务流程

![月塔业务流程图](assets/tower.svg)

[单独打开矢量图（可放大）](assets/tower.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入月塔"]) --> B["处理月塔重置提示"]
    B --> C["打开楼层列表"]
    C --> D{"有楼层可挑战？"}
    D -->|无或已通关| Z[["返回大厅"]]
    D -->|有| E["① 准备战斗"]
    E --> F{"体力不足?"}
    F -->|是| G[["资源补充流程"]]
    G -->|允许继续| R8(["返回 ①"])
    G -->|不再补充| Z
    F -->|否| H["开始战斗"]
    H --> I[["自动战斗流程"]]
    I --> J{"战斗结果?"}
    J -->|失败| Z
    J -->|全部通关| Z
    J -->|可选择装置| K["选择装置"]
    K --> L["结算并挑战下一层"]
    L --> R17(["返回 ①"])
    Z --> M(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[自动战斗流程](common.md#战斗监督) / [资源补充流程](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 使用现有队伍，按实际游戏页面处理战斗指南及恢复提示；装置选择固定取中间选项，当前全部通关为第25层。

失败视为不能继续推进，不重打；征服终点不再点击关闭。首月阶段选择支持范围需实机复核。公共战斗监督接管后，月塔保留自己的装置及结算逻辑。

## 源码依据

- [games/epic7/tower.py](../../games/epic7/tower.py#L603-L722)
- [games/epic7/tower.py](../../games/epic7/tower.py#L835-L1074)
- [games/epic7/tower.py](../../games/epic7/tower.py#L1203)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
