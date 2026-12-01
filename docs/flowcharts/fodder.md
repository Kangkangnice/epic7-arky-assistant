# 狗粮

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

进入指定特别篇关卡，按设置次数重复挑战。

## 业务流程

![狗粮业务流程图](assets/fodder.svg)

[单独打开矢量图（可放大）](assets/fodder.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入指定狗粮关卡"]) --> B["① 准备战斗<br/>及选择队伍"]
    B --> C{"体力不足?"}
    C -->|是| D[["公共生命之叶补充"]]
    D -->|可继续| R4(["返回 ①"])
    D -->|停止| Z[["公共回大厅"]]
    C -->|否| E["切换普通战斗<br/>或开始战斗"]
    E --> F[["公共战斗监督"]]
    F --> G["处理通关及结算"]
    G --> H["出现重新进行并计一轮"]
    H --> I{"达到目标次数?"}
    I -->|否| J["重新进行"]
    J --> R12(["返回 ①"])
    I -->|是| Z
    Z --> K(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [生命之叶补充](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

这里采用运行器的目标次数约束与状态机业务计数表达。失败分支和最终一次是否完全抑制重开动作仍需要结合基类及定向测试复核；本图不宣称实机闭环。

## 源码依据

- [games/epic7/fodder.py](../../games/epic7/fodder.py#L186-L310)
- [games/epic7/fodder.py](../../games/epic7/fodder.py#L385-L415)
- [games/epic7/runner_base.py](../../games/epic7/runner_base.py#L627)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
