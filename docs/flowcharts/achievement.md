# 成就领取

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

遍历成就分类，优先全部领取，再领取效果升级。

## 业务流程

![成就领取业务流程图](assets/achievement.svg)

[单独打开矢量图（可放大）](assets/achievement.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入成就页"]) --> B["① 查看当前分类"]
    B --> C{"可以全部领取？"}
    C -->|是| D["领取奖励并关闭弹窗"]
    D --> R4(["返回 ①"])
    C -->|否| E{"有效果升级?"}
    E -->|是| F["领取效果升级奖励"]
    F --> G["确认升级或跳过剧情"]
    G --> R8(["返回 ①"])
    E -->|否| H{"已查看全部分类或达到切换上限？"}
    H -->|否| I["优先查看未检查且有红点的分类"]
    I --> R11(["返回 ①"])
    H -->|是| J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 当前实现按四个成就分类的查看记录或切换上限结束，优先切换尚未查看且有红点的分类。

代码终点按分类访问记录或切换上限判断，不是按四类逐一获得独立领取成功回执；这是当前实现的边界。

## 源码依据

- [games/epic7/achievement.py](../../games/epic7/achievement.py#L284-L420)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
