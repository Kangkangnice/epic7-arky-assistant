# 活动小游戏（已结束）

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

### 功能简介

历史活动小游戏，当前活动已结束。

### 业务流程图

![业务流程图](../flowcharts/assets/survivor.svg)

[放大查看](../flowcharts/assets/survivor.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["手动进入初始卡片选择页"]) --> B["② 选择初始卡片"]
    B --> C["① 开始游戏并移动"]
    C --> D{"当前游戏进度？"}
    D -->|战斗进行中| R4(["返回 ①"])
    D -->|可以升级| E["选择强化"]
    E --> R6(["返回 ①"])
    D -->|结算| F["重新进行"]
    F --> G["累计次数"]
    G --> H{"达到设定次数？"}
    H -->|否| R10(["返回 ②"])
    H -->|是| I(["结束任务，留在活动内"])
    D -->|异常或超时| X(["异常停止任务"])
```

</details>

共享流程见[公共业务流程](../flowcharts/common.md)。

### 业务规则

- 启动前手动进入初始卡片选择页；选择卡片、移动、升级时选择强化，结算后重新进行，在稳定结算页发出重新进行输入后累计一次（不单独等待初始卡片页回执）；未达目标时下一轮再确认初始卡片页。达到次数后留在活动内，由玩家退出。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

### 页面识别与执行契约

- 采用自身移动、升级与结算状态机，不引用回合制自动战斗监督；稳定结算页执行重新进行后计数，未到最后一轮才再次等待初始卡片页；最后一轮没有独立回页确认，异常与超时按自身路径停止。升级弹窗、未知页期间不移动摇杆。

### 安全约束

- 无自动导航与回大厅；活动复刻时必须重新确认入口及操作安全，不能把历史能力标为当前可用。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

### 验收证据

活动恢复时再验证入口、摇杆、长时间存活及连续两轮。

### 源码与回归

[games/epic7/evidence/survivor.py](../../games/epic7/evidence/survivor.py) · [games/epic7/survivor.py](../../games/epic7/survivor.py) · [tests/test_survivor_choice.py](../../tests/test_survivor_choice.py) · [tests/test_survivor_evidence.py](../../tests/test_survivor_evidence.py) · [tests/test_survivor_runner.py](../../tests/test_survivor_runner.py)
