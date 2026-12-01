# 主线

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

根据主线当前关卡持续推进剧情和战斗，资源或队伍强度不足时结束。

## 业务流程

![主线业务流程图](assets/story.svg)

[单独打开矢量图（可放大）](assets/story.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入主线或从当前进度继续"]) --> B{"① 当前是剧情还是战斗？"}
    B -->|剧情| C["推进剧情"]
    B -->|战斗| D["② 准备战斗"]
    D --> E{"体力不足?"}
    E -->|是| F[["资源补充流程"]]
    F -->|可继续| R6(["返回 ②"])
    F -->|不再补充| Z["停止推进"]
    E -->|否| G["开始普通战斗"]
    G --> H[["自动战斗流程"]]
    H --> I{"战斗失败?"}
    I -->|是| Z
    I -->|否| J["战斗结算及领取奖励"]
    C --> K["继续下一关或剧情"]
    J --> K
    K --> R15(["返回 ①"])
    Z --> L[["返回大厅"]]
    L --> M(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[自动战斗流程](common.md#战斗监督) / [资源补充流程](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 只从已支持的游戏页面继续，使用现有队伍；剧情观看或跳过按游戏实际页面处理，快速战斗按现有规则切换为普通战斗。

主线在任务中心按自然结束设置，而非固定关卡数。未识别的章节解锁或关卡结束页面不能假定为成功，完整章节终点需结合实际页面进一步验证。

## 源码依据

- [games/epic7/story.py](../../games/epic7/story.py#L1157-L1214)
- [games/epic7/story.py](../../games/epic7/story.py#L1202-L1490)
- [games/epic7/story.py](../../games/epic7/story.py#L1694-L1785)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
