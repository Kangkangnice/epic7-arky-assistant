# 刷书签

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

扫描秘密商店，按启用商品与刷新额度购买；刷新次数为零仍扫一遍货架。

## 业务流程

```mermaid
flowchart TD
    A([进入秘密商店或接手续跑]) --> B[扫描货架上段]
    B --> C{有启用且可购的商品?}
    C -->|有| D[核对商品及价格]
    D -->|符合| E[提交一次购买并核对结果]
    D -->|不符或无法确认| X[停止本路线并记录异常]
    E -->|成功| C
    E -->|金币不足| Z[汇总已确认收获]
    E -->|结果不明| X
    C -->|没有| F{下段已扫完?}
    F -->|否| G[滑动至下段并扫描]
    G --> C
    F -->|是| H{还有刷新额度?}
    H -->|否| Z
    H -->|是| I[核对3天空石报价并刷新一次]
    I -->|新货架已确认| B
    I -->|天空石不足| Z
    I -->|结果不明或报价不符| X
    Z --> J[[公共回大厅]]
    J --> K([结束])
```

公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

最后一次刷新出的货架仍会扫描。友情点数默认开启，上限10个。当前交易回执不明属于普通路线失败，公共入口可能继续尝试回大厅，段间检查后可能执行下一项；玩家应安全停止整轮并核对资源。参见[维护说明](../maintenance/shop_refresh.md#异常与收尾)。

## 源码依据

- [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py#L1011-L1158)
- [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
