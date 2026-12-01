# 装备制作

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

选择讨伐套装类别与装备部位，每轮制作10件，按整理设置处理轮间结果。

## 业务流程

![装备制作业务流程图](assets/craft_equipment.svg)

[单独打开矢量图（可放大）](assets/craft_equipment.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入装备制作"]) --> B["选择制作类型及部位"]
    B --> C["确认单批制作数量"]
    C --> D["① 确认制作"]
    D --> E{"出现制作结果？"}
    E -->|是| F["累计制作批次"]
    E -->|结果异常或不明| X(["异常停止任务"])
    F --> G{"达到设定批次？"}
    G -->|是| Z[["返回大厅"]]
    G -->|否| H{"整理方式?"}
    H -->|不整理| I["再次制作"]
    H -->|出售或萃取| J["整理装备"]
    J --> K["出售或萃取装备"]
    K --> I
    I --> R14(["返回 ①"])
    Z --> L(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 每批固定 10 件；按设置选择讨伐类型、装备部位及是否出售/萃取。整理时沿用快速选择规则，当前最后一批不进入整理分支。

**待审查：** `next_step` 在结果页计数后立即判断是否达到目标，先于整理分支。因此按当前顺序，达到目标的最后一炉不进入本路线的出售/萃取分支。是否符合用户预期需确认，本文未改代码。资源不足的实际页面与退出分类仍需结合实机和测试核验。

## 源码依据

- [games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py#L110-L247)
- [games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py#L511-L596)
- [games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py#L678-L712)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
