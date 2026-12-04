# 英雄合成

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

处理符合条件的英雄，进行刻印记忆或传送多余副本。当前两端均可启动，PC 完整实机闭环仍待验；可启动不等于稳定支持。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/hero_synthesis.svg)

[放大查看](../flowcharts/assets/hero_synthesis.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入英雄列表"]) --> B["① 查看筛选后的英雄"]
    B --> C{"当前英雄的刻印等级？"}
    C -->|SSS| D["跳过当前英雄"]
    C -->|无法确认| X["无法确认时等待或停止"]
    C -->|非SSS| E{"有刻印红点？"}
    E -->|有| S{"当前英雄确认是三星？"}
    S -->|三星| F["进入刻印页面"]
    S -->|非三星| D
    S -->|未知| X
    F --> G{"② 材料可用于刻印？"}
    G -->|可添加材料| H["添加刻印材料"]
    H --> R9(["返回 ②"])
    G -->|可以合成| I["合成并确认结果"]
    I --> R11(["返回 ①"])
    G -->|发现SSS材料| J["停止刻印，检查原英雄能否传送"]
    J --> K{"当前目标可安全传送？"}
    E -->|无，紧邻同名SSS本体的副本| K
    E -->|无，其他| D
    K -->|是| L["传送确认的英雄"]
    L --> M["确认传送结果，返回英雄列表"]
    M --> R18(["返回 ①"])
    K -->|SSS，返回列表| R18
    K -->|未知| X
    G -->|无法确认| X
    D --> N{"还有英雄可检查?"}
    N -->|是| R22(["返回 ①"])
    N -->|否| O[["返回大厅"]]
    O --> P(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 进入刻印前必须确认当前目标为三星；非三星跳过，无法确认星级则等待或停止。该星级护栏不等同于传送或材料卡的独立星级校验。SSS 英雄优先保护，不作为刻印材料或传送目标。
- 有刻印机会时添加材料并合成；发现 SSS 材料时停止刻印，重新核对原待刻印的非 SSS 英雄能否传送，绝不是传送 SSS 材料。另一个传送入口为紧邻同名 SSS 本体的无红点副本。传送不可撤销，开始前核对英雄筛选。
- 当前对材料卡星级没有独立限制判据；不能把「只合成三星」理解为所有被消耗材料均已验证三星。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 两端使用共享徽章分档。原样分数达到 SSS 阈值时跳过，缺失或非有限评分记为 UNKNOWN，普通英雄还需英雄信息页和按钮饱和度证据。灰区只有明确读到 D 级印记才归入非 SSS。D 字样取自 12 月 4 日伊顿超时帧，同一搜索区域内满 SSS 与同名副本均未命中。材料和传送实机闭环待验。
- 必需判据及候选模板加载、构造、证据、护栏测试四道 fail-closed；可选的最高献身提示仅为补充，不进入必需证据。SSS 徽记多候选逐尺度全面匹配，不能只在死区展开；传送只验当前高亮行。筛选及徽章分档使用只返回有限分数的评分接口，不将多峰或低分误作唯一点击候选。
- 传送回列表会清空筛选，进刻印前以名称行星条跨度复核三星，不靠筛选或连通域数；红点统一使用共享 HSV 与紧凑几何判据；部分裁切圆点需通过英雄信息页证据及形状复核，不使用平台专属模板。
- 材料进槽观察值独立于动作对象，使用 in_page_evidence 而非自造字段；未知评级/材料写心跳、分数和首帧诊断。传送身份必须连续确认、阶段单向推进、结果覆盖层优先关闭。
- 两端在刻印页连续确认返回箭头、无可见材料且合成按钮不可用后，才返回英雄列表换人。预览不累计证据，画面中断后重新确认。列表页量共享印记图，分类读不出时保持未知并收工。

<a id="危险边界"></a>
### 安全约束

- 不识别 SSS/星级/当前传送对象不点；合成和传送只按确认后的安全条件发动作，确认后不重发。不得通过降阈值或可选判据规避安全门。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

相邻同名副本、退出 SSS 材料、筛选清空后四星跳过和材料星级风险仍需专项验收。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/evidence/hero_synthesis.py](../../games/epic7/evidence/hero_synthesis.py) · [games/epic7/global_popups.py](../../games/epic7/global_popups.py) · [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py) · [games/epic7/hero_vision.py](../../games/epic7/hero_vision.py) · [games/epic7/modes.py](../../games/epic7/modes.py) · [tests/test_hero_synthesis.py](../../tests/test_hero_synthesis.py)

- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L970-L1050)
- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L1210-L1480)
- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L812-L968)

