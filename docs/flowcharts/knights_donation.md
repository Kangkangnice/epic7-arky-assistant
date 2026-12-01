# 骑士团捐赠

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

进入骑士团活动，处理请求支援、支援成员和每周任务奖励。

## 业务流程

![骑士团捐赠业务流程图](assets/knights_donation.svg)

[单独打开矢量图（可放大）](assets/knights_donation.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入骑士团"]) --> B["打开活动及资源支援"]
    B --> C{"可以请求支援?"}
    C -->|是| D["选择花并确认请求"]
    C -->|否| E["① 检查成员支援列表"]
    D --> E
    E --> F{"有可支援且材料<br/>足够的成员?"}
    F -->|是| G["选择并确认支援"]
    G --> H["核对支援结果<br/>并收起奖励"]
    H --> R9(["返回 ①"])
    F -->|否| I{"还能继续扫描?"}
    I -->|是| J["向下查看成员"]
    J --> R12(["返回 ①"])
    I -->|否| K["② 进入每周任务"]
    K --> L{"有里程碑或任务奖励?"}
    L -->|有| M["领取并关闭奖励"]
    M --> R16(["返回 ②"])
    L -->|无| N[["公共回大厅"]]
    N --> O(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

材料不足的成员跳过。支援回执与奖励必须区分，不能把发送支援按钮当作成功。

## 源码依据

- [games/epic7/knights_donation.py](../../games/epic7/knights_donation.py#L684-L889)
- [games/epic7/knights_donation.py](../../games/epic7/knights_donation.py#L916-L1024)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
