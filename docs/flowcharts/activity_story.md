# 活动剧情

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

需单独运行，玩家先打开当前活动的观看故事页面。

## 业务流程

![活动剧情业务流程图](assets/activity_story.svg)

[单独打开矢量图（可放大）](assets/activity_story.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["手动进入观看故事页"]) --> B{"① 本期故事已看完？"}
    B -->|是| Z(["结束任务，留在活动内"])
    B -->|否| C["观看故事或挑战关卡"]
    C --> D{"当前是剧情还是战斗？"}
    D -->|剧情| E["推进剧情"]
    D -->|战斗| F[["自动战斗流程"]]
    E --> G["返回观看故事列表"]
    F --> H["战斗结算"]
    H --> G
    G --> I{"返回后故事进度有变化？"}
    I -->|是| R11(["返回 ①"])
    I -->|否| J{"连续无进展已达上限？"}
    J -->|否| R13(["返回 ①"])
    J -->|是| Z
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[自动战斗流程](common.md#战斗监督)。

## 业务边界与审查提示

- 本期看完的游戏标志是「观看/战斗」按钮不再消耗票券；返回原页面后连续两次没有进展也会结束。必须真正离开并返回页面才判断进度。

活动剧情继承主线战斗与剧情处理；无进展必须先发生有效往返，加载中仍停在同一页不算。该路线不自动回大厅。

## 源码依据

- [games/epic7/activity_story.py](../../games/epic7/activity_story.py#L465-L540)
- [games/epic7/activity_story.py](../../games/epic7/activity_story.py#L569-L669)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
