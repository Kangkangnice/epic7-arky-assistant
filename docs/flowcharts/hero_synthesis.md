# 英雄合成

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

筛选并逐个检查英雄，执行刻印记忆或符合条件的传送；均属于不可逆操作。

## 业务流程

![英雄合成业务流程图](assets/hero_synthesis.svg)

[单独打开矢量图（可放大）](assets/hero_synthesis.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入英雄列表"]) --> B["① 查看筛选后的英雄"]
    B --> C{"当前英雄的刻印等级？"}
    C -->|SSS| D["跳过当前英雄"]
    C -->|无法确认| X["无法确认时等待或停止"]
    C -->|非SSS| E{"可以进行刻印？"}
    E -->|是| F["进入刻印页面"]
    F --> G{"② 材料可用于刻印？"}
    G -->|可添加材料| H["添加刻印材料"]
    H --> R9(["返回 ②"])
    G -->|可以合成| I["合成并确认结果"]
    I --> R11(["返回 ①"])
    G -->|发现SSS材料| J["停止刻印，检查原英雄能否传送"]
    J --> K{"确认原英雄可安全传送？"}
    E -->|否且符合传送条件| K
    E -->|否且不符合| D
    K -->|是| L["传送确认的英雄"]
    L --> M["确认传送结果，返回英雄列表"]
    M --> R18(["返回 ①"])
    K -->|不能确认| X
    G -->|无法确认| X
    D --> N{"还有英雄可检查?"}
    N -->|是| R22(["返回 ①"])
    N -->|否| O[["返回大厅"]]
    O --> P(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 图中「原英雄」是正在进行刻印的非 SSS 英雄，不是刻印材料。传送前仍须确认英雄身份及安全条件；不消耗、不传送 SSS 英雄。

SSS 不得作为材料或传送目标。发现 SSS 材料可能转入处理当前非 SSS 英雄的传送分支，并不是传送 SSS 材料。筛选、相邻重复卡片、不同端材料槽和传送连续性的完整分支需进一步逐段复核；不可用本图替代安全契约。

## 源码依据

- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L970-L1050)
- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L1210-L1480)
- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L812-L968)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
