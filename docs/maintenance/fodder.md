# 狗粮

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑


### 功能简介

在指定狗粮关卡重复挑战，使用现有队伍。


### 业务流程图

![业务流程图](../flowcharts/assets/fodder.svg)

[放大查看](../flowcharts/assets/fodder.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入指定狗粮关卡"]) --> B["① 准备战斗"]
    B --> C{"体力不足?"}
    C -->|是| D[["资源补充流程"]]
    D -->|可继续| R4(["返回 ①"])
    D -->|停止| Z[["返回大厅"]]
    C -->|否| E["开始普通战斗"]
    E --> F[["自动战斗流程"]]
    F --> G["战斗结算"]
    G --> H["确认可重新进行并累计次数"]
    H --> I{"达到设定次数？"}
    I -->|否| J["重新进行"]
    J --> R12(["返回 ①"])
    I -->|是| Z
    Z --> K(["结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [资源补充流程](../flowcharts/common.md#生命之叶补充) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 从支线故事进入指定特别篇与关卡，按设置次数重复挑战，体力不足按资源补充设置处理。确认结算出现「重新进行」时累计一次，未达目标再重开。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发


### 页面识别与执行契约

- 共享普通战斗和资源补充；状态机在 replay 出现时更新计数并生成重开动作，基类负责目标次数限制。最终轮抑制重开与失败分支仍需验证。


### 安全约束

- 不以点击重新进行直接当作完成；补充不获授权或额度用尽停止。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。



### 验收证据

入口到连续重开的实机闭环、最后一轮与计数仍待验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/fodder.py](../../games/epic7/fodder.py) · [tests/test_epic7_fodder.py](../../tests/test_epic7_fodder.py) · [tests/test_fodder_runner.py](../../tests/test_fodder_runner.py)

- [games/epic7/fodder.py](../../games/epic7/fodder.py#L186-L310)
- [games/epic7/fodder.py](../../games/epic7/fodder.py#L385-L415)
- [games/epic7/runner_base.py](../../games/epic7/runner_base.py#L627)

