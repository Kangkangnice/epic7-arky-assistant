# 社区签到（国服）

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

只支持国服模拟器。进入社区完成签到、支持的积分任务及启用商品兑换。

## 业务流程

![社区签到（国服）业务流程图](assets/community.svg)

[单独打开矢量图（可放大）](assets/community.svg)

循环优先使用直角返回箭头；仅在跨段或无法无交叉布线时保留圆圈接续符。B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["大厅进入游戏社区"]) --> B["横屏切换为竖屏社区"]
    B --> C{"已签到?"}
    C -->|否| D["签到并关闭成功提示"]
    C -->|是| E["进入我的任务"]
    D --> E
    E --> F{"① 有未完成<br/>且支持的任务?"}
    F -->|有| G["按任务要求<br/>浏览或分享等"]
    G --> H["返回我的任务核对进度"]
    H --> R9(["返回 ①"])
    F -->|没有| I["② 进入兑换中心"]
    I --> J{"有启用且未达<br/>限购的商品?"}
    J -->|有| K["打开商品及订单"]
    K --> L{"确认键可用?"}
    L -->|是| M["提交一次兑换"]
    M --> N{"成功提示且限<br/>购次数加一?"}
    N -->|是| R16(["返回 ②"])
    N -->|回执不明| X(["保留现场并停止整轮"])
    L -->|否| O["退出社区并转回横屏"]
    J -->|无| O
    O --> P[["公共回大厅"]]
    P --> Q(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

默认兑换行动力和两类下级万能强化石，按每日限购，金币卡不在清单。进入我的任务途经兑换中心时不提前兑换。数据不明或网络恢复失败会按自身故障路径停止，不应视作兑换完成。

## 源码依据

- [games/epic7/community.py](../../games/epic7/community.py#L1769-L2084)
- [games/epic7/community.py](../../games/epic7/community.py#L2092-L2229)
- [games/epic7/community.py](../../games/epic7/community.py#L2758-L2946)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
