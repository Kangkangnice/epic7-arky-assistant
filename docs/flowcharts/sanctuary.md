# 圣域收菜

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

进入圣域精灵之森，先领取可领资源，再尝试照料。

## 业务流程

![圣域收菜业务流程图](assets/sanctuary.svg)

[单独打开矢量图（可放大）](assets/sanctuary.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入圣域"]) --> B["① 进入精灵之森"]
    B --> C{"有可领取的资源?"}
    C -->|有| D["领取可领资源"]
    D --> E["关闭领取完成弹窗"]
    E --> R5(["返回 ①"])
    C -->|没有| F{"可以照料?"}
    F -->|是| G["照料精灵"]
    G --> R8(["返回 ①"])
    F -->|否| H["查看资源倒计时"]
    H --> I[["返回大厅"]]
    I --> J(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 精灵之森按现有顺序领取第一项可领资源、关闭提示后重新检查；照料用于加速第三行成长，最后查看三行倒计时。

领取优先于照料；并非收取圣域所有建筑资源。

## 源码依据

- [games/epic7/sanctuary.py](../../games/epic7/sanctuary.py#L326-L400)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
