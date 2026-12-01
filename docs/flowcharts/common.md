# 公共业务流程

[返回总览](README.md) · [工程架构](../ARCHITECTURE.md)

公共流程只表达已共用的业务环节。路线自己的进入方式、队伍选择、胜负处理、结算奖励和完成次数仍由各路线决定；不能因为画面相似就认为实现相同。

## 战斗监督

![战斗监督业务流程图](assets/common-1.svg)

[单独打开矢量图（可放大）](assets/common-1.svg)

圆圈数字表示返回同号节点，B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["路线发起或接手续战斗"]) --> B{"已确认进入战斗?"}
    B -->|是| C{"① 自动战斗已开启?"}
    B -->|出现战前业务页面| D["交回原路线处理"]
    C -->|否且可确认关闭| E["尝试开启自动战斗"]
    E --> R5(["返回 ①"])
    C -->|是| F["监控战斗进展"]
    F --> G{"已出现该路线<br/>定义的结果页?"}
    G -->|否| R8(["返回 ①"])
    G -->|是| H(["交回原路线处理结算"])
    B -->|无法确认或超时| X(["故障停止"])
    E -->|无法确认或超时| X
    F -->|异常或超时| X
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


公共监督不决定某次胜负是否算完成，也不统一领取各路线的奖励。战前业务页面是移交结果之一，不等于战斗完成。月塔装置、远征招募、竞技场战绩等留给原路线。活动小游戏不共用这一环节。

源码：[战斗监督](../../core/battle_supervisor.py#L156) · [普通运行器](../../games/epic7/runner_base.py#L146) · [事务运行器](../../games/epic7/transactional_runner_base.py#L394) · [战前模式识别](../../games/epic7/pre_battle.py)。

## 生命之叶补充

![生命之叶补充业务流程图](assets/common-2.svg)

[单独打开矢量图（可放大）](assets/common-2.svg)

圆圈数字表示返回同号节点，B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["出现行动力不足提示"]) --> B{"已开启补充<br/>且未达上限?"}
    B -->|否| Z(["停止本路线<br/>继续消耗体力"])
    B -->|是| C{"生命之叶可用?"}
    C -->|否| Z
    C -->|是| D["选择生命之叶"]
    D --> E["等待确认购买可用"]
    E --> F["确认补充"]
    F --> G{"补充结果已确认?"}
    G -->|是| H["按路线规则记账并恢复"]
    G -->|不明| X(["按路线异常规则停止"])
```

</details>


共享的是预算和两段式选择；各路线负责自己的回执、记账与退出，不保证所有实现完全一致。源码：[共享预算及决策](../../games/epic7/stamina.py#L55)。

## 返回大厅

![返回大厅业务流程图](assets/common-3.svg)

[单独打开矢量图（可放大）](assets/common-3.svg)

圆圈数字表示返回同号节点，B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["路线完成或可<br/>安全提前结束"]) --> B{"① 是否已脱离<br/>局内且允许返回?"}
    B -->|否| C["由原路线处理局内<br/>退场或保留现场"]
    C --> R3(["返回 ①"])
    B -->|是| D["② 从可用<br/>返回入口回大厅"]
    D --> E{"确认大厅?"}
    E -->|是| F(["可接下一任务"])
    E -->|否且允许继续恢复| R7(["返回 ②"])
    E -->|恢复失败或停止| X(["记录收尾问题并<br/>保留已完成业务量"])
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


不是每条路线都回大厅；活动剧情、历史小游戏按各自约定留在活动内。回执不明、人工停止等分支不可盲目回大厅。源码：[公共回大厅](../../games/epic7/home_return.py) · [路线收尾声明](../../games/epic7/finish_home.py) · [任务入口](../../main.py) · [路线终点](../maintenance/route_finish_points.md)。

## 多任务编排

![多任务编排业务流程图](assets/common-4.svg)

[单独打开矢量图（可放大）](assets/common-4.svg)

圆圈数字表示返回同号节点，B 编号表示转至对应接续点。

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["按勾选顺序启动"]) --> B{"① 有下一项任务?"}
    B -->|否| Z["汇总结果及<br/>允许的末尾巡检"]
    B -->|是| C{"当前端支持该项?"}
    C -->|否| D["记录不支持或跳过"]
    D --> R5(["返回 ①"])
    C -->|是| E{"段间大厅检查通过?"}
    E -->|否| X["停止后续任务"]
    E -->|是或首项无需检查| F["执行本路线"]
    F --> G{"运行结论?"}
    G -->|正常或资源不足| H["保留业务数量<br/>及收尾结果"]
    G -->|普通故障| I["记录故障与收尾结果"]
    G -->|人工停止或特殊交易回执不明| X
    H --> R13(["返回 ①"])
    I --> R14(["返回 ①"])
    X --> J["汇总已完成项目<br/>并跳过末尾巡检"]
    Z --> K(["整轮结束"])
    J --> K
```

</details>

带圈编号为循环接续点：遇到「返回 ①」等节点时，从图中相同编号处继续，不表示任务结束。


段间检查是下一项的准入，不是把上一项失败改为成功。社区兑换及竞技场购旗的回执不明会停止整轮；刷书签当前普通故障路径仍可能继续。源码：[每日编排](../../games/epic7/daily_tasks.py#L432) · [任务入口](../../main.py) · [桌面工作进程](../../desktop/worker.py)。更完整的运行生命周期见[架构说明](../ARCHITECTURE.md#桌面任务生命周期)。

基于 `638bea9` 的业务主干静态梳理，未进行运行验证。
