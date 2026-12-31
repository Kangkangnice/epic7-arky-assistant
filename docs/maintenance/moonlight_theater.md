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
    A[["进入月光剧场并归位"]] --> B{"① 当前剧场值得进入？"}
    B -->|未处理且免费或可探门票| C["进入剧场"]
    C -->|分集页| D{"可领观览奖励？"}
    C -->|门票弹窗| H
    B -->|已处理或非免费且门票用尽| N["切换下一个剧场"]
    D -->|是| E["领取奖励"]
    E --> M["登记已处理，退出剧场"]
    D -->|否| F{"当前分集已完成？"}
    F -->|是| M
    F -->|否| G["进行观览"]
    G --> H{"观览入口落点？"}
    H -->|免费、指南或直接入场| J["确认观览并推进剧情"]
    H -->|已有门票且确认可用| I["提交一次门票使用"]
    I -->|取得观览回执| J
    I -->|回执未明| X(["保留现场，本条待确认"])
    H -->|需购票或无法使用门票| K["取消并标记门票用尽"]
    K --> M
    J --> L{"需要战斗？"}
    L -->|是| S[["自动战斗流程"]]
    S --> T["继续剧情或处理结算"]
    L -->|否| T
    T --> P["回分集页，等待并领取可领奖励"]
    P --> M
    M --> N
    N --> O{"中间海报发生变化？"}
    O -->|是| R1(["返回 ①"])
    O -->|否，达到列表停止条件| Q[["返回大厅"]]
    Q --> Z(["结束"])
```

</details>

#### 月光剧场进入与归位

![月光剧场进入与归位](../flowcharts/assets/moonlight_theater-2.svg)

[放大查看](../flowcharts/assets/moonlight_theater-2.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["游戏大厅"]) --> B["进入支线故事主页"]
    B --> C["打开月光剧场入口"]
    C --> D["确认剧场选择页"]
    D --> E["① 向左归位"]
    E --> F{"海报无变化或归位预算耗尽？"}
    F -->|否| R1(["返回 ①"])
    F -->|是| G(["开始向右巡检"])
    C -->|转场失败| X(["异常停止本条"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **入口与范围**：从大厅进入支线故事主页，打开月光剧场，不以入口免费角标作为拦截条件。先向左归位，海报不再变化或归位预算耗尽后从当前落点向右巡检。预算耗尽不证明已到最左。
- **观览与跳过**：未处理剧场优先确认免费状态；门票未确认用尽时允许进入非免费剧场探票。分集页先检查可领奖励；已完成的分集直接退出。进入剧情后不重复观览，本次已处理或放弃的剧场不再进入。门票购买或不可用时取消并跳过整个当前剧场；门票用尽后继续巡检其他免费剧场，不消耗金币购票。
- **结算**：提交已有门票一次，确认观览指南、剧情或战斗回执后继续；回执不明保留现场，结束本条并标记待确认。剧情可能触发战斗或战后继续剧情，回分集页后有界等待可领奖标记；无标记不证明奖励到账。向右切换后中间海报无变化达到列表停止条件，按正常出口返回大厅。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

PC 与模拟器统一使用 1920×1080 游戏原图，识别区域和点击位置均以原图像素为准。只有本轮实际提交领奖后，才核对观览专属回执和关闭控件；确认返回分集或列表后才完成记账。等待这笔回执时保留未经弹窗处置的现场，不开启通用「点击关闭」。真实截图离线回放覆盖取消金币购票、免费观览、已有门票与领取回执，仍须实机验收。

- PC 和已确认的国际服模拟器在入口卡片原尺寸未命中时，共用[入口卡片尺寸判据](../decisions/0009-universal-vision-contract.md)。只按卡片中心打开列表。
- 入口绿 F 只作日志提示，不能拦截路线；海报区变化判断最左/最右，预览状态回滚不应吞推进。已进入剧情即登记，避免无橙点重复观览，奖励橙点用模板或固定色相像素及宽限期。
- 购买与使用门票按排他标题区分，购买弹窗优先且只取消；券用尽以购买提示判断，不读未证实的底部数字。取消后不再重入同剧场。
- 字幕坐标须在分集页为空白区域，CLEAR 需点击；字幕动作名附画面指纹但稳定签名只取动作族。海报换页只比海报区域；返回/观览字形需排除遮罩。
- 剧情自动触发战斗，由共享战斗判据确认后交给战斗监督，战后可能回剧情而非结算；非战斗不给自动开关。正常收尾若仍在剧情页，只有限推进字幕直到可返回。
- 两端从蓝色按钮提交一次已有门票，等待观览指南、剧情或战斗页确认。等待期间按钮变灰仍属回执未明，超时原地停止核对。购买弹窗标题和观看按钮使用同一套文字补救。

<a id="危险边界"></a>
### 安全约束

- 金币购票禁止，已持有门票按授权使用；不能因门票耗尽漏掉免费观览。未知页面不猜，手动停止与异常遵守公共收尾边界。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

跨剧场、剧情战斗与门票耗尽后免费分集待当前候选复验。

观览指南及已有门票弹窗的 PC 文字兜底有离线回放证据；当前候选完整实机闭环仍待核验。

### 源码与回归

[core/matcher.py](../../core/matcher.py) · [core/supervisor.py](../../core/supervisor.py) · [desktop/catalog.py](../../desktop/catalog.py) · [games/epic7/evidence/moonlight_theater.py](../../games/epic7/evidence/moonlight_theater.py) · [games/epic7/modes.py](../../games/epic7/modes.py) · [games/epic7/moonlight_theater.py](../../games/epic7/moonlight_theater.py) · [tests/test_moonlight_theater.py](../../tests/test_moonlight_theater.py) · [tests/test_moonlight_original_contracts.py](../../tests/test_moonlight_original_contracts.py)
