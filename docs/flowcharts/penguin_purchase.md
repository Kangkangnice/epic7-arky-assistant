# 企鹅购买

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

从精灵之森成长祭坛进入企鹅巢穴，每轮固定购买50只。

## 业务流程

![企鹅购买业务流程图](assets/penguin_purchase.svg)

[单独打开矢量图（可放大）](assets/penguin_purchase.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入圣域精灵之森"]) --> B["② 打开成长<br/>祭坛及企鹅巢穴"]
    B --> C["打开数量弹窗"]
    C --> D{"报价符合预期?"}
    D -->|否| X(["停止购买"])
    D -->|是| E{"① 数量为50只?"}
    E -->|否| F["点击最多并核对数量"]
    F -->|达到50| R7(["返回 ①"])
    F -->|仍不足且不再重试| X
    E -->|是| G["提交一次购买"]
    G -->|红叶不足| X
    G -->|成长完成| H["关闭完成弹窗并计一轮"]
    H --> I{"达到目标轮数?"}
    I -->|否| R13(["返回 ②"])
    I -->|是| J[["公共回大厅"]]
    J --> K(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

不购买零散数量；单轮固定50只。报价不符或数量不能达到50时停止购买。异常停止后的通用收尾按任务入口规则处理。

## 源码依据

- [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py#L80-L157)
- [games/epic7/penguin_purchase.py](../../games/epic7/penguin_purchase.py#L469-L491)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
