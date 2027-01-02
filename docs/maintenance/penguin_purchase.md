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
    A(["进入圣域精灵之森"]) --> B["打开成长祭坛"]
    B --> C["② 确认企鹅巢穴分组及首列报价，打开购买"]
    C --> D{"数量和报价可确认？"}
    D -->|否| X(["异常停止购买"])
    D -->|是| E{"① 数量达到单批上限？"}
    E -->|否| F["选择最多数量"]
    F -->|仍可核对| R7(["返回 ①"])
    F -->|数量不足且达到上限| X
    E -->|是| G["提交购买"]
    G -->|资源不足或结果不明| X
    G -->|出现成长完成弹窗| H["关闭弹窗并确认返回成长祭坛"]
    H --> I{"累计批次达到设定次数？"}
    I -->|否| R13(["返回 ②"])
    I -->|是| J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **入口**：从圣域主页进入精灵之森，打开成长祭坛，核对企鹅巢穴分组及首列102红叶报价后点该列购买；不单独点击分组标签，不选择其他列。
- 每批固定50只，红叶不足或数量无法达到50时停止购买，不买零散数量。报价应为单只102红叶、整批5100红叶；确认成长完成、关闭提示并回到成长祭坛才累计一批。报价、数量、货币不足或结果不明按当前识别异常停止，不购买零散数量。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

模板、搜索区、文字佐证与动作点统一使用 1920×1080 原图像素；识别阈值、数量与价格判据不变。收尾仅在已确认购入至少一批且当前帧重新确认成长祭坛时，向公共回大厅流程提供祭坛页身份。数量弹窗、未关闭的完成提示及未知页面不能作为同一返回依据。

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 进入扣费动作前同时确认购买商品标题、红叶、正确报价和购买数量；quantity_50_50 与 full_price/unit_price 配对校验。巢穴、祭坛、精灵之森同名控件靠页面证据区分。覆盖层先判，关闭只在已确认完成弹窗使用。双端通过公共会话原样观察，保留原阈与搜索区；页面排除项必须明确未命中（含完成弹窗对数量、祭坛及森林页的排除），未知/歧义不得视为排除成功，数量未知不得补点最多或购买。单目标动作须唯一定位，诊断同口径。
- mark_issued 锁定一次购买及关闭动作；commit(close-complete) 后才增加批次并清除锁。点最多次数有界，未知页、报价不符或资源不足停止。
- 精灵之森标题、成长祭坛按钮、成长祭坛标题、企鹅巢穴标签四处纯文字锚点直接按限区 OCR 唯一读字（裁区域放大 2 倍、文字完全一致、置信度不低于 0.62 且区域内唯一命中），双端共用同一读法；模板匹配、数量与价格阈值不变，读不到按未知处理。模拟器精灵之森及成长祭坛现场正例、双端离线 OCR 复核，以及错页、数量弹窗和完成弹窗反例见[路线回归](../../tests/test_epic7_penguin_purchase.py)。

<a id="危险边界"></a>
### 安全约束

- 不可重复确认扣费，不按零散量购买；失败不能计入成功批次。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="现行事实"></a>
<a id="已知缺口"></a>
### 验收证据

红叶不足与 PC 目标入口待验。

### 源码与回归

[games/epic7/evidence/penguin_purchase.py](../../games/epic7/evidence/penguin_purchase.py) · [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py) · [tests/test_epic7_penguin_purchase.py](../../tests/test_epic7_penguin_purchase.py) · [tests/test_penguin_purchase.py](../../tests/test_penguin_purchase.py)
