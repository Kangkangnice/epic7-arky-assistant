# 装备制作

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

在钢铁工坊按设置批量制作装备并选择是否整理。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/craft_equipment.svg)

[放大查看](../flowcharts/assets/craft_equipment.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入装备制作"]) --> B["选择制作类型及部位"]
    B --> C["确认单批制作数量"]
    C --> D["① 确认制作"]
    D --> E{"出现制作结果？"}
    E -->|是| F["累计制作批次"]
    E -->|结果异常或不明| X(["异常停止任务"])
    F --> G{"达到设定批次？"}
    G -->|是| Z[["返回大厅"]]
    G -->|否| H{"整理方式?"}
    H -->|不整理| I["再次制作"]
    H -->|出售或萃取| J["整理装备"]
    J --> K["出售或萃取装备"]
    K --> I
    I --> R14(["返回 ①"])
    Z --> L(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 一次运行只选一种讨伐和一个部位，每批10件，默认20批。消耗讨伐材料和金币；出售/萃取按游戏内快速选择预设，助手不评价装备价值。
- 当前制作计数达到设定批次即结束，最后一批不进入本路线的整理分支。背包满时正常提前结束；金币/材料不足页面仍待验。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 未选部位靠底部提示，已选靠制作按钮，互斥；制作、出售、萃取确认弹窗优先判，正文区分语义，不把可变件数放入模板。结果页与整理态共享「制作完毕」标题，标题模板未命中时可用前景文字佐证，仍由工具栏区分状态，重新制作按钮各自定位。
- 讨伐及部位固定坐标由来源页保护，数量10档须独立白底复核（qty_10_selected 阈值以现行证据为准）。两个独立闩锁防重复制作和整理确认，结果页确认才计数。
- 背包满由全局弹窗正文+取消识别，点取消后通过 EquipmentBagFull 正常结束；未识别则故障停止。接力只接受制作页，不接受确认框/结果等危险入口。
- PC 文字类锚点走类别级兜底（原样优先、失败后限区文字佐证/低通近原生尺度，阈值不变）。现场帧 `craft_menu_pc_live_20261204` 正是靠 OCR 视觉兜底补上 1.01 尺度才认出「制作次数 1/10」页。

<a id="危险边界"></a>
### 安全约束

- 制作、出售、萃取不可逆。仅在对应确认正文和可用按钮齐备时一次提交，整理必须先快速选择；不得扩大选择范围。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实"></a>
<a id="已知缺口"></a>
### 验收证据

模拟器三种整理方式有记录；当前候选最后一批是否应整理、材料/金币不足、PC 整理分支与回大厅待核。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py) · [games/epic7/evidence/craft_equipment.py](../../games/epic7/evidence/craft_equipment.py) · [tests/test_epic7_craft_equipment.py](../../tests/test_epic7_craft_equipment.py)

- [games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py#L110-L247)
- [games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py#L511-L596)
- [games/epic7/craft_equipment.py](../../games/epic7/craft_equipment.py#L678-L712)

