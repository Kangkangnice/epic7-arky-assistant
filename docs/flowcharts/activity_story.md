# 活动剧情

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

需单独运行，玩家先打开当前活动的观看故事页面。

## 业务流程

![活动剧情业务流程图](assets/activity_story.svg)

[单独打开矢量图（可放大）](assets/activity_story.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["手动进入观看故事页"]) --> B{"① 票券标记<br/>表示已看完?"}
    B -->|是| Z(["留在当前活动页面结束"])
    B -->|否| C["点击观看故事<br/>或进入战斗"]
    C --> D{"内容类型?"}
    D -->|剧情| E["推进或跳过剧情"]
    D -->|战斗| F[["公共战斗监督"]]
    E --> G["返回观看故事列表"]
    F --> H["处理通关和结算"]
    H --> G
    G --> I{"有效往返后<br/>进度有变化?"}
    I -->|是| R11(["返回 ①"])
    I -->|否| J{"连续两次无进展?"}
    J -->|否| R13(["返回 ①"])
    J -->|是| Z
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督)。

## 业务边界与审查提示

活动剧情继承主线战斗与剧情处理；无进展必须先发生有效往返，加载中仍停在同一页不算。该路线不自动回大厅。

## 源码依据

- [games/epic7/activity_story.py](../../games/epic7/activity_story.py#L465-L540)
- [games/epic7/activity_story.py](../../games/epic7/activity_story.py#L569-L669)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
