# 活动小游戏（已结束）

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

历史活动路线，当前不可使用。玩家先将游戏停在指定首卡页。

## 业务流程

![活动小游戏（已结束）业务流程图](assets/survivor.svg)

[单独打开矢量图（可放大）](assets/survivor.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["手动停在活动首卡页"]) --> B["② 选择初始卡片"]
    B --> C["① 进入小游戏<br/>并按路线移动"]
    C --> D{"当前局内状态?"}
    D -->|战斗进行中| R4(["返回 ①"])
    D -->|升级选择| E["选择强化并继续"]
    E --> R6(["返回 ①"])
    D -->|结算| F["点击重新进行"]
    F --> G["确认回到首<br/>卡页并计一轮"]
    G --> H{"达到目标次数?"}
    H -->|否| R10(["返回 ②"])
    H -->|是| I(["停在活动内由玩家退出"])
    D -->|未知持续或超时| X(["停止并保留异常"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


## 业务边界与审查提示

使用自身的局内移动与升级处理，不引用公共回合制战斗监督。复刻时需重新验证入口、动作及结算。

## 源码依据

- [games/epic7/survivor.py](../../games/epic7/survivor.py#L328-L402)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
