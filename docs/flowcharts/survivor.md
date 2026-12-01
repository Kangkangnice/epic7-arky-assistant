# 活动小游戏（已结束）

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

历史活动路线，当前不可使用。玩家先将游戏停在指定首卡页。

## 业务流程

![活动小游戏（已结束）业务流程图](assets/survivor.svg)

[单独打开矢量图（可放大）](assets/survivor.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["手动进入初始卡片选择页"]) --> B["② 选择初始卡片"]
    B --> C["① 开始游戏并移动"]
    C --> D{"当前游戏进度？"}
    D -->|战斗进行中| R4(["返回 ①"])
    D -->|可以升级| E["选择强化"]
    E --> R6(["返回 ①"])
    D -->|结算| F["重新进行"]
    F --> G["返回初始卡片页并累计次数"]
    G --> H{"达到设定次数？"}
    H -->|否| R10(["返回 ②"])
    H -->|是| I(["结束任务，留在活动内"])
    D -->|异常或超时| X(["异常停止任务"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


## 业务边界与审查提示

- 这是历史活动，启动前需要手动进入初始卡片选择页。按原移动路线执行，出现结算后点击「重新进行」，确认回到首卡页才累计次数。

使用自身的局内移动与升级处理，不引用公共回合制战斗监督。复刻时需重新验证入口、动作及结算。

## 源码依据

- [games/epic7/survivor.py](../../games/epic7/survivor.py#L328-L402)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
