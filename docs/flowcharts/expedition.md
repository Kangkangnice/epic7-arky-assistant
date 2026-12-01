# 远征

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

消耗自己的通缉传单，当前状态机选择难度三并在战斗后处理公开招募。

## 业务流程

![远征业务流程图](assets/expedition.svg)

[单独打开矢量图（可放大）](assets/expedition.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入远征"]) --> B["① 打开自己<br/>的通缉传单"]
    B --> C{"有可用传单?"}
    C -->|无| Z[["公共回大厅"]]
    C -->|有| D["选择第一张可出发传单"]
    D --> E["选择并确认难度三"]
    E --> F["准备战斗"]
    F --> G{"需选择队伍?"}
    G -->|是| H["使用现有队伍<br/>并开始战斗"]
    G -->|否| I[["公共战斗监督"]]
    H --> I
    I --> J["确认战斗结果"]
    J --> K{"已胜利结束?"}
    K -->|是| L["关闭胜利结果"]
    K -->|仍可招募| M["公开招募并确认"]
    L --> N["回到远征主页"]
    M --> N
    N --> O{"达到目标轮数?"}
    O -->|否| R18(["返回 ①"])
    O -->|是| Z
    Z --> P(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

当前代码的难度决策为难度三；难度一、二不能仅凭游戏可选就画成已有功能。战斗后公开招募的各页面回执仍待实机验收。

## 源码依据

- [games/epic7/expedition.py](../../games/epic7/expedition.py#L512-L625)
- [games/epic7/expedition.py](../../games/epic7/expedition.py#L625-L716)
- [games/epic7/expedition.py](../../games/epic7/expedition.py#L825)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
