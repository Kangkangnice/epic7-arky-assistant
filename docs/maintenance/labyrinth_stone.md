# 迷宫强化石

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

前往指定迷宫流浪商人购买目标商品，不负责通关迷宫。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/labyrinth_stone.svg)

[放大查看](../flowcharts/assets/labyrinth_stone.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入迷宫"]) --> B["选择迷宫及队伍"]
    B --> C["进入迷宫并跳过剧情等提示"]
    C --> D{"① 已到流浪商人?"}
    D -->|否| E["向西移动或打开<br/>地图寻找出口"]
    E --> F{"能否继续前往商人？"}
    F -->|找到传送出口| G["确认传送"]
    G --> R7(["返回 ①"])
    F -->|确认战斗或达到寻路失败条件| H1["记录撤退原因"]
    H1 --> H["放弃迷宫并退出"]
    D -->|是| I["② 打开商店"]
    I --> J{"有目标商品可买？"}
    J -->|有| K["选择商品并确认购买"]
    K --> R12(["返回 ②"])
    J -->|无，仍可查看| L["下滑查看商品"]
    L --> R14(["返回 ②"])
    J -->|已查看完| M["离开商店"]
    M --> H
    H --> N["确认退出迷宫"]
    N --> O[["返回大厅"]]
    O --> Q{"是否因中途阻断撤退？"}
    Q -->|是| X(["任务失败，保留购买记录"])
    Q -->|否| P(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 确认选中指定区域后进入队伍，寻路至商人。「完成探险」的区域仍可选中。确认真实战斗或达到寻路失败条件时按退出路线处理，保留阻断原因，返回大厅后仍记任务失败。画面暂未稳定时等待。购买设置的强化石、友情点数或书签，查看完商店后退出迷宫再回大厅。
- 购物消耗金币，当前不读金额、不设置单价上限；购买数是程序统计，实际扣费与到账需核对。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 房间与真实战斗分开判别，不能以没看见地图按钮判放弃；地图标记、房间和详情需独立证据，传送确认只允许本路线已发起的目标。导航标签按选中状态识别，半透明蓝控件按颜色存在性。
- 强化石须类别、石字及可购买白字同行匹配；其他授权商品使用各自名称判据。购买确认框必须由 buy_armed 放行，陌生确认框取消；bought 在确认动作生成时增加，不是到账证明。
- 商店浮层压暗快捷菜单仍可能匹配，须先退商店、退房间、确认迷宫详情，再交公共回大厅。
- 详情页要求同帧识别首行区域标签和选中框才能进入队伍。商店未巡检完便回到大厅时，当轮记失败。
- PC 文字类锚点可走类别级兜底（原样优先、失败后低通近原生尺度，仍用原阈值）。同一 ROI 内仅文字不同的「选择队伍/开始战斗」按钮不启用，避免低通互串。

<a id="危险边界"></a>
### 安全约束

- 确认购买与放弃战斗不可逆，来源或商品证据不明不乱点；退出不是购买成功证据。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

退出链路已有验证，逐笔商品与资源直接核对仍待验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/evidence/labyrinth_stone.py](../../games/epic7/evidence/labyrinth_stone.py) · [games/epic7/home_return.py](../../games/epic7/home_return.py) · [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py) · [games/epic7/modes.py](../../games/epic7/modes.py) · [games/epic7/navigation.py](../../games/epic7/navigation.py) · [tests/test_labyrinth_stone.py](../../tests/test_labyrinth_stone.py)

- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L777-L889)
- [games/epic7/labyrinth_stone.py](../../games/epic7/labyrinth_stone.py#L892-L1244)

