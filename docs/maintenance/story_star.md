# 主线补星（暂缓）

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="一这条路线在游戏里干什么"></a>
### 功能简介

检查指定主线章节并尝试补齐未满星关卡（当前暂缓）。

<a id="二页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/story_star.svg)

[放大查看](../flowcharts/assets/story_star.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入主线章节列表"]) --> B["① 查看当前章节"]
    B --> C{"本章已满星？"}
    C -->|是| D["切换下一章"]
    C -->|否| E["② 查看关卡列表"]
    E --> F{"关卡满星或达到挑战上限？"}
    F -->|是| G["查看下一关"]
    F -->|否| H["进入关卡准备战斗"]
    H --> I[["自动战斗流程"]]
    I --> J["战斗结算并检查星数"]
    J --> R10(["返回 ②"])
    G --> K{"本章关卡已查看完？"}
    K -->|否| R12(["返回 ②"])
    K -->|是| D
    D --> L{"所有目标章节已查看完？"}
    L -->|否| R15(["返回 ①"])
    L -->|是| M[["返回大厅"]]
    M --> N(["结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [资源补充流程](../flowcharts/common.md#生命之叶补充) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 范围仅第6时代和 Episode 1–5，外传及 Episode 6 不补。一轮扫完六个目标章节，次数不可调；满星篇章和满星关卡跳过，未满星才挑战，达到尝试上限或条件不满足可跳过。体力按设置补充。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="三判据为什么这么设计"></a>
<a id="-战斗判据一条已经被验证过的结论别推翻它"></a>
<a id="战斗画面的本路线补正2026-11-10"></a>
<a id="pc-上ui-画小约-3的正确解法"></a>
<a id="框架语义踩过别改回去"></a>
### 页面识别与执行契约

- 开场强制回篇章选择并点左列第1项，换章先归位到最左；仅接篇章/小节列表，不接准备和结算页。左列当前选中项缺独立正向判据，不能假定点坐标即范围确认。
- 横翻用滚轮不拖拽，归位一次50格最多3次，只比卡片区域，三个滚动动作允许重复但全局 _MAX_ACTIONS=200；落点须在画布内，边缘半卡先滚至可见。
- 篇章满星比对斜杠两侧数字形状；小节绿勾有大小两候选，开战前再次复核星条件，结算逐页确认后回小节列表，不使用主线下一关。打完仍未满星的处理有尝试上限。
- 战斗共享判据保持不动，只在有效帧且共享未识别时用本路线右上 HUD 白掩膜及多尺度补正；结算页与无效帧保持原结论。

<a id="四危险边界"></a>
### 安全约束

- 满星不开战，不能为单张 PC 帧放宽共享战斗阈值。已超过范围或星数证据冲突时不得盲目继续。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="五现行事实"></a>
<a id="六已知缺口"></a>
### 验收证据

六章闭环、换章归位、满星矛盾、奖励入口与补体力仍待实机复验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[core/pc_window.py](../../core/pc_window.py) · [core/runtime.py](../../core/runtime.py) · [games/epic7/evidence/story_star.py](../../games/epic7/evidence/story_star.py) · [games/epic7/stamina.py](../../games/epic7/stamina.py) · [games/epic7/story_star.py](../../games/epic7/story_star.py) · [games/epic7/story_star_cards.py](../../games/epic7/story_star_cards.py) · [tests/test_story_star.py](../../tests/test_story_star.py)

- [games/epic7/story_star.py](../../games/epic7/story_star.py#L692-L895)
- [games/epic7/story_star.py](../../games/epic7/story_star.py#L442-L475)
- [games/epic7/story_star.py](../../games/epic7/story_star.py#L1120-L1139)

