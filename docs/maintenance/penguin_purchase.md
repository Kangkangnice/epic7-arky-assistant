# 企鹅购买

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

在精灵之森成长祭坛批量购买企鹅。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/penguin_purchase.svg)

[放大查看](../flowcharts/assets/penguin_purchase.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入圣域精灵之森"]) --> B["② 进入企鹅巢穴"]
    B --> C["选择购买数量"]
    C --> D{"价格正确？"}
    D -->|否| X(["停止购买"])
    D -->|是| E{"① 数量达到单批上限？"}
    E -->|否| F["选择最多数量"]
    F -->|数量足够| R7(["返回 ①"])
    F -->|数量不足且已达重试上限| X
    E -->|是| G["购买企鹅"]
    G -->|资源不足| X
    G -->|购买成功| H["确认结果并累计批次"]
    H --> I{"达到设定批次？"}
    I -->|否| R13(["返回 ②"])
    I -->|是| J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 每批固定50只，红叶不足或数量无法达到50时停止购买，不买零散数量。报价应为单只102红叶、整批5100红叶；确认成长完成并关闭提示才累计一批。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 进入扣费动作前同时确认购买商品标题、红叶、正确报价和购买数量；quantity_50_50 与 full_price/unit_price 配对校验。巢穴、祭坛、精灵之森同名控件靠页面证据区分。覆盖层先判，关闭只在已确认完成弹窗使用。双端通过公共会话原样观察，保留原阈与搜索区；页面排除项必须明确未命中（含完成弹窗对数量、祭坛及森林页的排除），未知/歧义不得视为排除成功，数量未知不得补点最多或购买。单目标动作须唯一定位，诊断同口径。
- mark_issued 锁定一次购买及关闭动作；commit(close-complete) 后才增加批次并清除锁。点最多次数有界，未知页、报价不符或资源不足停止。
- 精灵之森标题等文字类锚点在 PC 上可走类别级兜底（原样优先、失败后低通近原生尺度，仍用原阈值）；现场帧 `forest_pc_live_20261204` 的 `forest_title` 原样 0 命中、低通 0.952，回归要求识别为精灵之森并点「成长祭坛」。

<a id="危险边界"></a>
### 安全约束

- 不可重复确认扣费，不按零散量购买；失败不能计入成功批次。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实"></a>
<a id="已知缺口"></a>
### 验收证据

红叶不足与 PC 目标入口待验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/evidence/penguin_purchase.py](../../games/epic7/evidence/penguin_purchase.py) · [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py) · [tests/test_epic7_penguin_purchase.py](../../tests/test_epic7_penguin_purchase.py) · [tests/test_penguin_purchase.py](../../tests/test_penguin_purchase.py)

- [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py#L80-L157)
- [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py#L469-L491)

