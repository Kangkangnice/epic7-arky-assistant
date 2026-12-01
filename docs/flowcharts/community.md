# 社区签到（国服）

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

只支持国服模拟器。进入社区完成签到、支持的积分任务及启用商品兑换。

## 业务流程

![社区签到（国服）业务流程图](assets/community.svg)

[单独打开矢量图（可放大）](assets/community.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["大厅进入游戏社区"]) --> B["进入社区页面"]
    B --> C{"已签到?"}
    C -->|否| D["签到并关闭成功提示"]
    C -->|是| E["进入我的任务"]
    D --> E
    E --> F{"① 有可自动完成的未完成任务？"}
    F -->|有| G["完成社区任务"]
    G --> H["返回任务列表查看进度"]
    H --> R9(["返回 ①"])
    F -->|没有| I["② 进入兑换中心"]
    I --> J{"有设置兑换且未达限购的商品？"}
    J -->|有| K["选择兑换商品"]
    K --> L{"可以兑换？"}
    L -->|是| M["兑换商品"]
    M --> N{"确认兑换成功？"}
    N -->|是| R16(["返回 ②"])
    N -->|兑换结果不明| X(["原地停止全部任务"])
    L -->|否| O["退出社区并转回横屏"]
    J -->|无| O
    O --> P[["返回大厅"]]
    P --> Q(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 只自动完成当前版本支持的社区任务，例如浏览、分享；兑换成功须出现成功提示且限购次数增加。购买确认只提交一次。

默认兑换行动力和两类下级万能强化石，按每日限购，金币卡不在清单。进入我的任务途经兑换中心时不提前兑换。数据不明或网络恢复失败会按自身故障路径停止，不应视作兑换完成。

## 源码依据

- [games/epic7/community.py](../../games/epic7/community.py#L1769-L2084)
- [games/epic7/community.py](../../games/epic7/community.py#L2092-L2229)
- [games/epic7/community.py](../../games/epic7/community.py#L2758-L2946)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
