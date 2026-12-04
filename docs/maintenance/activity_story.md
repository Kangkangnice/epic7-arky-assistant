# 活动剧情

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑


### 功能简介

自动观看本期活动故事及其中的战斗。


### 业务流程图

![业务流程图](../flowcharts/assets/activity_story.svg)

[放大查看](../flowcharts/assets/activity_story.svg)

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

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督)。

### 业务规则

- 启动前手动停在「观看故事」页，单独运行。观看剧情或挑战后返回列表继续；按钮不再消耗活动票券表示本期看完，连续两次真实往返仍无进展也结束。结束留在活动内。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发


### 页面识别与执行契约

- 复用主线剧情、战斗、体力、结算处理。观看故事页优先识别原有标题，模板未命中时使用限区文字佐证。通过标题后，识别右下按钮左侧胶片图标确认已看完。图标取自现有 11 月 29 日 PC 夹具，未看完页的票券图标继续走原观看流程。兜底要求真正离开并返回，再比较故事列表与按钮。


### 安全约束

- 不自动寻找活动入口、不强行回大厅；未确认已离开页面不计无进展。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。



### 验收证据

本期已看完的正例与当前候选完整收尾仍待验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/activity_story.py](../../games/epic7/activity_story.py) · [tests/test_epic7_activity_story.py](../../tests/test_epic7_activity_story.py)

- [games/epic7/activity_story.py](../../games/epic7/activity_story.py#L465-L540)
- [games/epic7/activity_story.py](../../games/epic7/activity_story.py#L569-L669)

