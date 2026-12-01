# 主线补星（暂缓）

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

遍历第6时代及 Episode 1–5，尝试补未满星的小节。当前暂缓，不代表已开放使用。

## 业务流程

![主线补星（暂缓）业务流程图](assets/story_star.svg)

[单独打开矢量图（可放大）](assets/story_star.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入主线章节列表"]) --> B["① 检查当前篇章"]
    B --> C{"篇章满星?"}
    C -->|是| D["切换下一篇章"]
    C -->|否| E["② 打开小节列表"]
    E --> F{"小节满星或<br/>达到尝试上限?"}
    F -->|是| G["检查下一小节"]
    F -->|否| H["进入小节并准备战斗"]
    H --> I[["公共战斗监督"]]
    I --> J["处理结算并<br/>重新检查星数"]
    J --> R10(["返回 ②"])
    G --> K{"小节列表已扫完?"}
    K -->|否| R12(["返回 ②"])
    K -->|是| D
    D --> L{"所有目标篇章已扫完?"}
    L -->|否| R15(["返回 ①"])
    L -->|是| M[["公共回大厅"]]
    M --> N(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [生命之叶补充](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

体力不足按补充预算处理，无法继续时结束。达到小节尝试上限不等于补满星；整个路线仍处于暂缓状态。

## 源码依据

- [games/epic7/story_star.py](../../games/epic7/story_star.py#L692-L895)
- [games/epic7/story_star.py](../../games/epic7/story_star.py#L442-L475)
- [games/epic7/story_star.py](../../games/epic7/story_star.py#L1120-L1139)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
