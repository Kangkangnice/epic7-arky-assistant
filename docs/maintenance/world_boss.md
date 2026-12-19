# 世界首领战

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

### 功能简介

挑战骑士团世界首领并领取奖励。

### 业务流程图

![业务流程图](../flowcharts/assets/world_boss.svg)

[放大查看](../flowcharts/assets/world_boss.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入骑士团世界首领战"]) --> B["① 检查每周宝箱"]
    B --> C{"可领取宝箱且有点击预算？"}
    C -->|是| D["领取宝箱"]
    D --> R4(["返回 ①"])
    C -->|否或预算耗尽| E{"还有出战次数且可以挑战？"}
    E -->|否| Z[["返回大厅"]]
    E -->|是| F["组成战斗队伍，必要时自动配置"]
    F --> G["② 开始战斗"]
    G --> T{"出现体力补充弹窗？"}
    T -->|是| U[["资源补充流程"]]
    U -->|可继续| R1(["返回 ②"])
    U -->|不再补充| Z
    T -->|否| H[["自动战斗流程"]]
    H --> I["战斗结算，记录实际场次"]
    I --> J["全部开启奖励并确认结算"]
    J --> R13(["返回 ①"])
    Z --> L(["结束"])
```

</details>

公共流程引用：[资源补充](../flowcharts/common.md#生命之叶补充) · [自动战斗流程](../flowcharts/common.md#战斗监督) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **宝箱与次数**：先检查主页可领的每周宝箱，最多发出3次宝箱领取点击，再检查当日剩余出战次数；无次数或未开放时结束。实际结算场次单独统计，今日次数耗尽是自然终点，不按程序固定计数强行出战。
- 进入组成战斗队伍，队伍未配置时自动配置，开始战斗；体力不足按设置补充，预算耗尽或购买按钮不可用时停止。全部开启等级奖励宝箱并确认结算，回主页重新检查。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

### 页面识别与执行契约

- 主页「管理辅助队伍」或次数0/2、无法读数时选择队伍变灰用于资源类结束；宝箱检查优先于次数。
- 「今日次数已用完」是自然终点：结果行显示「完成」，实际场次取 `battles_done`（状态机 `completed_cycles` 恒为 0），未确认结算不多计一场。进场前次数就为 0 时写「今日次数已用完，本轮未出战」。
- 辅助队伍页点组成战斗队伍；配置页以三队槽位确实填上英雄判断是否需要自动配置，不能只看按钮颜色。结果页先打开等级奖励。「全部开启」提交一次，等待同一弹窗的前景按钮换成「确认」，再关闭弹窗并从结算页回主页。共享战斗监督接管，路线负责奖励与计数。
- 原图运行使用明确的输入坐标域：模板、文字、奖励按钮高亮、队伍槽位及次数判据复用原搜索边界，动作点维持路线参考坐标；每周宝箱和次数按钮的相对亮度按参考面积换算，不构造完整补边画面。战斗、奖励、体力优先级及输入回执不变。
- 主页与「选择队伍」页只能靠右侧按钮区分，按钮模板未命中时按精确文字确认，两端同一口径。
- 结算页右上「战斗结果」标题：面板半透明，底色随战斗画面变化（2026-12-10 A+ 帧原样/低通仅 0.51~0.55）。原样与低通都不过阈时，改用该搜索区的前景白字确认身份，不切模板口径、不动阈值；奖励弹窗仍由「战斗级别奖励」标题排除。

### 安全约束

- 无剩余次数不继续点选择队伍；未识别页面按通用故障规则停止。选择队伍、组队及结算奖励弹窗按公共5秒间隔、最多4次补点；每周宝箱同页领取仍为3秒，自动配置和体力弹窗暂保留原机制。战斗跳过的重试与结算等待遵循[战斗监督的时间预算](../TRANSITION_CONTRACTS.md#战斗监督的时间预算)。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

### 验收证据

次数耗尽退出已有验证；有剩余次数的完整出战、领奖及收尾仍待当前候选实机复验。

### 源码与回归

[games/epic7/evidence/world_boss.py](../../games/epic7/evidence/world_boss.py) · [games/epic7/world_boss.py](../../games/epic7/world_boss.py) · [tests/test_world_boss_evidence.py](../../tests/test_world_boss_evidence.py) · [tests/test_world_boss_resume.py](../../tests/test_world_boss_resume.py) · [tests/test_world_boss_runner.py](../../tests/test_world_boss_runner.py)
