# 宠物领养

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

先检查免费领养，再按选项查看宠物用品商店。

## 业务流程

![宠物领养业务流程图](assets/pet_adoption.svg)

[单独打开矢量图（可放大）](assets/pet_adoption.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入宠物屋"]) --> B["打开领养弹窗"]
    B --> C{"明确可免费领养?"}
    C -->|是| D["免费领养并关闭结果"]
    C -->|仅付费| E["关闭领养弹窗"]
    C -->|无法确认| X(["停止并记录异常"])
    D --> E
    E --> F["① 进入用品<br/>商店并浏览"]
    F --> G{"有启用且可<br/>购买的用品?"}
    G -->|有| H["选择用品并确认购买"]
    H --> R10(["返回 ①"])
    G -->|无| I[["公共回大厅"]]
    I --> J(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

不会付费领养宠物；用品购买由食物、玩具选项控制。图中确认购买不代表已经独立核对余额。

## 源码依据

- [games/epic7/pet_adoption.py](../../games/epic7/pet_adoption.py#L383-L610)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
