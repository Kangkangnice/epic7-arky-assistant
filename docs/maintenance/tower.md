# 月塔

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

自动挑战月塔，选择装置并逐层推进。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/tower.svg)

[放大查看](../flowcharts/assets/tower.svg)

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

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [资源补充流程](../flowcharts/common.md#生命之叶补充) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 使用现有队伍，处理重置、战斗指南和恢复提示；体力不足按设置补充。胜利后当前固定选中间装置继续下一层；失败不重打，征服第25层即结束。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 征服以稳定专有标题确认，不能用同槽位的下一层/征服按钮；资源类异常走正常收尾，不关闭最终征服屏。FAILED 页纳入战斗结果及接力。双端均将实际 CLEAR 或三选一视为战斗结束证据，CARD 分支以正向 CLEAR 证据转结算，不凭缺失卡面推断，不增加完成轮次。
- 重试以来源画面逐字节冻结为依据，区分全黑无效帧；画面变化只等待，不补点可能变义的按钮。共享自动战斗强证据优先，战斗指南覆盖层优先识别。
- 体力弹窗共享三锚点，素材/确认两步；记账在弹窗退出和 commit，预览不污染标记，购买确认不重发。共享模板、文本或尺度回退按共享规范，不能降低跨端排他性。
- 开战落点两端同一份固定点（2026-10-08 实测），不再按平台分别取按钮中心；判据仍要求「准备战斗」标题与开战按钮同帧可见，认不出就不出手。

<a id="危险边界"></a>
### 安全约束

- 征服即停、不重打；其他购买弹窗仅取消，体力补充只按设置授权。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

完整25层及连续两轮、首月阶段和 PC 顶层结算待验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[core/matcher.py](../../core/matcher.py) · [core/supervisor.py](../../core/supervisor.py) · [games/epic7/evidence/tower.py](../../games/epic7/evidence/tower.py) · [games/epic7/stamina.py](../../games/epic7/stamina.py) · [games/epic7/tower.py](../../games/epic7/tower.py) · [tests/test_epic7_tower.py](../../tests/test_epic7_tower.py) · [tests/test_tower_evidence.py](../../tests/test_tower_evidence.py) · [tests/test_tower_resume.py](../../tests/test_tower_resume.py)

- [games/epic7/tower.py](../../games/epic7/tower.py#L603-L722)
- [games/epic7/tower.py](../../games/epic7/tower.py#L835-L1074)
- [games/epic7/tower.py](../../games/epic7/tower.py#L1203)

