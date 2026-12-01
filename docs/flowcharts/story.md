# 主线

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

根据主线当前关卡持续推进剧情和战斗，资源或队伍强度不足时结束。

## 业务流程

![主线业务流程图](assets/story.svg)

[单独打开矢量图（可放大）](assets/story.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入主线或从<br/>支持的页面接续"]) --> B{"① 当前内容类型?"}
    B -->|剧情| C["观看或跳过剧情并确认"]
    B -->|战斗| D["② 准备战斗及<br/>使用现有队伍"]
    D --> E{"体力不足?"}
    E -->|是| F[["公共生命之叶补充"]]
    F -->|可继续| R6(["返回 ②"])
    F -->|不再补充| Z["停止推进"]
    E -->|否| G["切换普通战斗<br/>或开始任务"]
    G --> H[["公共战斗监督"]]
    H --> I{"战斗失败?"}
    I -->|是| Z
    I -->|否| J["处理通关、结算及奖励"]
    C --> K["识别下一关或剧情"]
    J --> K
    K --> R15(["返回 ①"])
    Z --> L[["公共回大厅"]]
    L --> M(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[战斗监督](common.md#战斗监督) / [生命之叶补充](common.md#生命之叶补充) / [返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

主线在任务中心按自然结束设置，而非固定关卡数。未识别的章节解锁或关卡结束页面不能假定为成功，完整章节终点需结合实际页面进一步验证。

## 源码依据

- [games/epic7/story.py](../../games/epic7/story.py#L1157-L1214)
- [games/epic7/story.py](../../games/epic7/story.py#L1202-L1490)
- [games/epic7/story.py](../../games/epic7/story.py#L1694-L1785)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
