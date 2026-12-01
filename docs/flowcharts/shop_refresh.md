# 刷书签

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

扫描秘密商店，按启用商品与刷新额度购买；刷新次数为零仍扫一遍货架。

## 业务流程

![刷书签业务流程图](assets/shop_refresh.svg)

[单独打开矢量图（可放大）](assets/shop_refresh.svg)

优先沿箭头阅读；圆圈数字仅用于不宜直接回线的循环，虚线框「接续：…」按业务名称对应同图节点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入秘密商店"]) --> B["② 查看商店上半部分"]
    B --> C{"① 有要购买且可买的商品？"}
    C -->|有| D["确认商品及价格"]
    D -->|符合| E["购买商品并确认结果"]
    D -->|价格或商品不符、无法确认| X["异常停止任务"]
    E -->|成功| R6(["返回 ①"])
    E -->|金币不足| Z["汇总购买结果"]
    E -->|结果不明| X
    C -->|没有| F{"商店下半部分已查看？"}
    F -->|否| G["下滑查看商品"]
    G --> R11(["返回 ①"])
    F -->|是| H{"还能刷新商店？"}
    H -->|否| Z
    H -->|是| I["确认刷新价格并刷新"]
    I -->|刷新成功| R15(["返回 ②"])
    I -->|天空石不足| Z
    I -->|结果不明或价格不符| X
    Z --> J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

- 从秘密商店当前进度接续时，仍按现有恢复规则执行。商店刷新前须确认 3 天空石报价；只购买设置允许且可购买的目标商品。

最后一次刷新出的货架仍会扫描。友情点数默认开启，上限10个。当前交易回执不明属于普通路线失败，公共入口可能继续尝试回大厅，段间检查后可能执行下一项；玩家应安全停止整轮并核对资源。参见[维护说明](../maintenance/shop_refresh.md#异常与收尾)。

## 源码依据

- [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py#L1011-L1158)
- [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
