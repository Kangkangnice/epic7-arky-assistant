# 月塔

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

自动挑战月塔，选择装置并逐层推进。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/tower.svg)

[放大查看](../flowcharts/assets/tower.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A[["经赛季菜单进入月塔"]] --> B["处理月塔重置提示"]
    B --> C["打开楼层列表"]
    C --> D{"有楼层可挑战？"}
    D -->|无或已通关| Z[["返回大厅"]]
    D -->|有| E["① 准备战斗，处理战斗指南及英雄恢复"]
    E --> F{"体力不足?"}
    F -->|是| G[["资源补充流程"]]
    G -->|允许继续| R8(["返回 ①"])
    G -->|不再补充| Z
    F -->|否| H["开始战斗"]
    H --> I[["自动战斗流程"]]
    I --> J{"战斗结果?"}
    J -->|失败| Z
    J -->|全部通关| Z
    J -->|可选择装置| K["选择装置"]
    J -->|直接结算| L
    K --> L["结算并挑战下一层"]
    L --> R17(["返回 ①"])
    Z --> M(["结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [资源补充流程](../flowcharts/common.md#生命之叶补充) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **入口**：从大厅进入战斗菜单，切至赛季页进入月塔，见[赛季路线入口](../flowcharts/common.md#赛季路线入口)。
- 使用现有队伍，处理重置、战斗指南和恢复提示；体力不足按设置补充。出现三选一时固定选中间装置，直接出现 CLEAR 则直接处理结算；继续下一层；失败不重打，征服第25层即结束。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

显式原图入口在两套识别策略下通过大厅进塔、装置和楼层结算回放。暗场景切自动须同时确认技能环、局部自动关闭图标和无前景遮挡；结算证据优先。暗场景回放的开启后画面借用远征的共用战斗界面，不是月塔连续实录。默认入口使用原图取图。

- 月塔主页「入场」共用同一字形模板，导航与路线锚点使用原有公共文字低通名单；PC 与确认国际服的模拟器在原样不过阈时按原尺寸低通复核，国服模拟器保持原样。导航仍同时要求月塔标题成立。
- 征服以稳定专有标题确认，不能用同槽位的下一层/征服按钮；资源类异常走正常收尾，不关闭最终征服屏。FAILED 页纳入战斗结果及接力。双端均将实际 CLEAR 或三选一视为战斗结束证据，CARD 分支以正向 CLEAR 证据转结算，不凭缺失卡面推断，不增加完成轮次。
- 楼层列表「选择队伍」按原阈值和搜索区复用 PC / 确认国际服模拟器文字候选，国服原样不变；与主页入场、准备战斗按钮分别验收。选择队伍后，准备战斗或已进入战斗均为合法落点；局内交公共战斗监督，不追加开战授权。重试以来源画面逐字节冻结为依据，区分全黑无效帧；画面变化只等待，不补点可能变义的按钮。共享自动战斗强证据优先，战斗指南覆盖层优先识别。战斗监督的结算、装置及自动关闭图标采用原图局部窗口；明确战斗控件布局为局内判据，原图暗色手动布局以同帧自动关闭图标补证，并排除覆盖层与结算。无 UI 画面只继续监督等待，不确认自动开启。
- 体力弹窗共享三锚点，素材/确认两步；记账在弹窗退出和 commit，预览不污染标记，购买确认不重发。共享模板、文本或尺度回退按共享规范，不能降低跨端排他性。
- 开战落点双端共用固定点，坐标标定见源码与对应夹具；仍须确认「准备战斗」标题与开战按钮同帧可见，证据不足不出手。

<a id="危险边界"></a>
### 安全约束

- 征服即停、不重打；其他购买弹窗仅取消，体力补充只按设置授权；已选素材、原体力弹窗和确认键仍成立时按公共预算补点，来源退出后只验收。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

完整25层及连续两轮、首月阶段和 PC 顶层结算待验。

### 源码与回归

[core/matcher.py](../../core/matcher.py) · [core/supervisor.py](../../core/supervisor.py) · [games/epic7/evidence/tower.py](../../games/epic7/evidence/tower.py) · [games/epic7/stamina.py](../../games/epic7/stamina.py) · [games/epic7/tower.py](../../games/epic7/tower.py) · [tests/test_epic7_tower.py](../../tests/test_epic7_tower.py) · [tests/test_tower_evidence.py](../../tests/test_tower_evidence.py) · [tests/test_tower_resume.py](../../tests/test_tower_resume.py)
