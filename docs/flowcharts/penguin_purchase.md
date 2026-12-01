# 企鹅购买

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

从精灵之森成长祭坛进入企鹅巢穴，每轮固定购买50只。

## 业务流程

![企鹅购买业务流程图](assets/penguin_purchase.svg)

[单独打开矢量图（可放大）](assets/penguin_purchase.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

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

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 每批固定 50 只，不购买零散数量；点击「最多」后仍不足且达到重试上限则停止。消耗红叶，出现「成长完成」并确认关闭后才累计批次。

不购买零散数量；单轮固定50只。报价不符或数量不能达到50时停止购买。异常停止后的通用收尾按任务入口规则处理。

## 源码依据

- [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py#L80-L157)
- [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py#L469-L491)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
