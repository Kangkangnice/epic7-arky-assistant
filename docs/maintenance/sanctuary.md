# 圣域收菜

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

领取精灵之森可领取的资源，必要时照料精灵。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/sanctuary.svg)

[放大查看](../flowcharts/assets/sanctuary.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入圣域"]) --> B["① 进入精灵之森"]
    B --> C{"有可领取的资源?"}
    C -->|有| D["领取可领资源"]
    D --> E["关闭领取完成弹窗"]
    E --> R5(["返回 ①"])
    C -->|没有| F{"可以照料?"}
    F -->|是| G["照料精灵"]
    G --> R8(["返回 ①"])
    F -->|否| H["查看资源倒计时"]
    H --> I[["返回大厅"]]
    I --> J(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 只处理精灵之森，不收取圣域其他建筑。优先从上到下领取可领资源，之后尝试照料加速成长，最后查看三行倒计时。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 导航、收菜和企鹅购买共用精灵之森行定位。原样未命中时，使用原搜索范围和门槛配合限区文字佐证。弹窗优先，底页必须明确排除弹窗。领取使用公共重复目标扫描，按行的 y 坐标排序，不按分数；坏响应、超过三行候选或照料证据未知不计作收工。照料存在与可用分别判定，保持原文字灰度转换、近白占比和阈值，不以昼夜绝对亮度判可点。
- 淡入淡出用稳定帧确认；claim-row 以奖励弹窗出现为出口，路线自己关闭已确认弹窗，不能静等或被守卫抢占。
- 「可领取」行等文字类锚点在 PC 上可走类别级重复文字扫描（原样优先、失败后低通近原生尺度，阈值不变）；坏响应与超出行数的候选仍不计作收工。
- 2026-12-08 起可领行加**身份判据**：像素没过阈的候选要读出「领取奖励」才算这一行（共享入口 `shared_text.scan_repeated_by_literal`，见[视觉契约 0009 的补记](../decisions/0009-universal-vision-contract.md)）。旧口径认不到就当「这页没得领」提前收工，漏领且无人知晓；现在**认不全就停**（抛 `InvalidVisualMeasurement`，路线按安全停止并留证）。
  - 候选门槛 **0.70** 由 `epic7_sanctuary` 全部 19 张夹具自 0.40 起扫实测定：真行 0.9733~1.0000 且全部读出「领取奖励」（OCR 0.795~0.797）；非本行最高 **0.550**（`popup_penguin`，弹窗把底页压暗，读不出字），其余噪声 0.242~0.355。⇒ 对噪声余量 0.15、对真行余量 0.27。
  - ⚠️ 这些数字来自**离线夹具**，不是实机标定；改门槛前先重跑该扫描。

<a id="危险边界"></a>
### 安全约束

- 领取和照料不可逆，失败保留已确认进度，不把异常收尾写成成功。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

第1行领取有弹窗证据，第3行倒计时变化的独立领取回执与照料仍需复验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/evidence/sanctuary.py](../../games/epic7/evidence/sanctuary.py) · [games/epic7/sanctuary.py](../../games/epic7/sanctuary.py) · [tests/test_sanctuary.py](../../tests/test_sanctuary.py)

- [games/epic7/sanctuary.py](../../games/epic7/sanctuary.py#L326-L400)

