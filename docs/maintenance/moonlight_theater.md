# 月光剧场

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

浏览月光剧场，观看可用分集并领取奖励。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/moonlight_theater.svg)

[放大查看](../flowcharts/assets/moonlight_theater.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入月光剧场"]) --> B["① 选择剧场及分集"]
    B --> C{"本集有奖励可领?"}
    C -->|是| D["领取奖励"]
    D --> R4(["返回 ①"])
    C -->|否| E{"本集已完成?"}
    E -->|是| F["跳过已完成分集"]
    E -->|否| G["选择观览"]
    G --> H{"出现门票弹窗?"}
    H -->|免费或直接观览| I["观看剧情"]
    H -->|可使用已有门票| J["使用门票"]
    J --> I
    H -->|需要买票或无法使用| K["取消观览该集"]
    I --> L{"有战斗?"}
    L -->|是| M[["自动战斗流程"]]
    M --> N["结算及领取奖励"]
    L -->|否| N
    N --> R17(["返回 ①"])
    F --> O{"还有可观看的分集？"}
    K --> O
    O -->|有| R20(["返回 ①"])
    O -->|无| P[["返回大厅"]]
    P --> Q(["结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 从最左剧场开始逐个检查；领取可领的奖励，跳过已完成分集。可免费观览则继续，允许使用已有门票，每剧场最多使用一张；不花金币买票。券用完仍继续查看免费剧场。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 入口绿 F 只作日志提示，不能拦截路线；海报区变化判断最左/最右，预览状态回滚不应吞推进。已进入剧情即登记，避免无橙点重复观览，奖励橙点用模板或固定色相像素及宽限期。
- 购买与使用门票按排他标题区分，购买弹窗优先且只取消；券用尽以购买提示判断，不读未证实的底部数字。取消后不再重入同剧场。
- 字幕坐标须在分集页为空白区域，CLEAR 需点击；字幕动作名附画面指纹但稳定签名只取动作族。海报换页只比海报区域；返回/观览字形需排除遮罩。
- 剧情自动触发战斗，由共享判据或本路线 HUD 多锚补正接手，战后可能回剧情而非结算；非战斗不给自动开关。正常收尾若仍在剧情页，只有限推进字幕直到可返回。
- 两端从蓝色按钮提交一次已有门票，等待观览指南、剧情或战斗页确认。等待期间按钮变灰仍属回执未明，超时原地停止核对。购买弹窗标题和观看按钮使用同一套文字补救。

<a id="危险边界"></a>
### 安全约束

- 金币购票禁止，已持有门票按授权使用；不能因门票耗尽漏掉免费观览。未知页面不猜，手动停止与异常遵守公共收尾边界。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

跨剧场、剧情战斗与门票耗尽后免费分集待当前候选复验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

2026-12-03 PC 实机（每日任务 21:26 启动，退出码 130 手动停止）：分集页点「进行观览」后弹出观览指南，标题判据原样 0.6866 未过 0.80，页面判为未知并停留在分集页；前三次点击未确认转场，第四次等待中由人工停止。同批离线对照中该标题低通为 0.8811，运行器回放给出一次 `confirm-guide (1120,796)`；PC「使用剧场门票」标题原样 0.7457 不足，但现有文字兜底可正确识别并给出 `accept-ticket (1108,839)`，不属业务故障。类别级推广缺独立留出，见[待办与缺口](../TODO.md)。

### 源码与回归

[core/matcher.py](../../core/matcher.py) · [core/supervisor.py](../../core/supervisor.py) · [desktop/catalog.py](../../desktop/catalog.py) · [games/epic7/evidence/moonlight_theater.py](../../games/epic7/evidence/moonlight_theater.py) · [games/epic7/modes.py](../../games/epic7/modes.py) · [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py) · [tests/test_moonlight_theater.py](../../tests/test_moonlight_theater.py)

- [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py#L821-L957)
- [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py#L961-L1155)
- [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py#L1447-L1456)

