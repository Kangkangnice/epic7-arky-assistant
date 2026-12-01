# 英雄合成

[流程总览](README.md) · [公共业务流程](common.md) · [现状与验收](../STATUS.md)

筛选并逐个检查英雄，执行刻印记忆或符合条件的传送；均属于不可逆操作。

## 业务流程

```mermaid
flowchart TD
    A([进入英雄列表]) --> B[核对筛选及英雄信息]
    B --> C{当前英雄状态?}
    C -->|SSS| D[保护当前英雄并检查下一张]
    C -->|无法确认| X[等待明确证据或停止]
    C -->|非SSS| E{刻印可用?}
    E -->|是| F[打开刻印记忆页]
    F --> G{材料安全且可合成?}
    G -->|可添加普通材料| H[添加材料并重新检查]
    H --> G
    G -->|达到合成条件| I[提交合成并处理结果]
    I --> B
    G -->|发现SSS材料| J[退出刻印并核对当前传送目标]
    J --> K{传送目标已确认且安全?}
    E -->|否且符合传送条件| K
    E -->|否且不符合| D
    K -->|是| L[选择目标并确认传送]
    L --> M[处理传送结果并重新核对列表]
    M --> B
    K -->|不能确认| X
    G -->|证据不明| X
    D --> N{还有英雄可检查?}
    N -->|是| B
    N -->|否| O[[公共回大厅]]
    O --> P([结束])
```

公共流程引用：[返回大厅](common.md#返回大厅)。

## 业务边界与审查提示

SSS 不得作为材料或传送目标。发现 SSS 材料可能转入处理当前非 SSS 英雄的传送分支，并不是传送 SSS 材料。筛选、相邻重复卡片、不同端材料槽和传送连续性的完整分支需进一步逐段复核；不可用本图替代安全契约。

## 源码依据

- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L970-L1050)
- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L1210-L1480)
- [games/epic7/hero_synthesis.py](../../games/epic7/hero_synthesis.py#L812-L968)

基于 [`638bea9`](https://github.com/Kangkangnice/epic7-arky-assistant/commit/638bea9844430dfb1e878653efdb2873a5b3457a) 的主要业务分支静态梳理；不等于实机验收。
