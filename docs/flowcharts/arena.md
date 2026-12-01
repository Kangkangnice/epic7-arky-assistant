# 竞技场

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

按设定的模式及场次挑战对手；玩家对战可配置名单及积分偏好。

## 业务流程

![竞技场业务流程图](assets/arena.svg)

[单独打开矢量图（可放大）](assets/arena.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入竞技场"]) --> B["处理每周排名及奖励"]
    B --> C["进入所选对战模式"]
    C --> D["① 检查每周对战<br/>奖励及对手列表"]
    D --> E{"有符合条件的对手?"}
    E -->|有| F["按名单和积分<br/>偏好选择对手"]
    E -->|无| G["尝试刷新或更换对手"]
    G -->|有新列表| R7(["返回 ①"])
    G -->|不能继续| Z["保留战绩"]
    F --> H["② 挑战并<br/>进入队伍或战斗"]
    H --> I{"旗帜不足?"}
    I -->|否| J[["公共战斗监督"]]
    I -->|是| K{"允许且能安全补旗?"}
    K -->|是| L["按资源选项购<br/>旗并核对回执"]
    K -->|否| Z
    L -->|确认成功| R15(["返回 ②"])
    L -->|回执不明| X(["原地停止整轮并对账"])
    J --> M["处理胜负或未知结果"]
    M --> N["确认回到对手<br/>列表并计一场"]
    N --> O{"达到目标场次?"}
    O -->|否| R20(["返回 ①"])
    O -->|是| Z
    Z --> P[["公共回大厅"]]
    P --> Q(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

优先名单用于排序而不是只打名单中的英雄；避战与积分偏好不是一回事。天空石购旗有设置上限，购买结果不明应保留现场；具体免费/付费刷新及模式回退细节仍需结合设置与完整分支复核。

## 源码依据

- [games/epic7/arena.py](../../games/epic7/arena.py#L1239-L1608)
- [games/epic7/arena.py](../../games/epic7/arena.py#L2309-L2467)
- [games/epic7/global_popups.py](../../games/epic7/global_popups.py)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
