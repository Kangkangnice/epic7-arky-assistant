# 骑士团捐赠

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

请求骑士团支援、支援其他成员并领取每周任务奖励。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/knights_donation.svg)

[放大查看](../flowcharts/assets/knights_donation.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入骑士团"]) --> B["进入资源支援"]
    B --> C{"可以请求支援?"}
    C -->|是| D["发起支援请求"]
    C -->|否| E["① 查看成员支援请求"]
    D --> E
    E --> F{"有可以支援的请求？"}
    F -->|是| G["支援成员"]
    G --> H{"收到支援奖励回执？"}
    H -->|是| H1["记录支援并关闭奖励"]
    H1 --> R9(["返回 ①"])
    H -->|未确认| X(["等待回执，超时停止"])
    F -->|否| I{"还有其他支援请求可查看？"}
    I -->|是| J["下滑查看支援请求"]
    J --> R12(["返回 ①"])
    I -->|否| K["② 进入每周任务"]
    K --> L{"有每周奖励可领？"}
    L -->|有| M["领取并关闭奖励"]
    M --> R16(["返回 ②"])
    L -->|无| N[["返回大厅"]]
    N --> O(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 每日可请求时选择花并发起支援；依次查看成员请求，材料不足时跳过，支援额度用完转每周任务。领取可领里程碑及任务奖励后返回大厅。已发出支援但回执不明时，等待而不是继续支援、下滑或进入每周任务；超时按路线规则停止。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 支援提交只在「持有与需求都读得出、且持有不低于需求」时点该行；读不出就不点，等待支援奖励回执。2026-12-07 用户拍板改为 fail-closed：读数缺失（如 OCR 置信度不足、整串文字不匹配）一律跳过该行，不再使用旧字模缺失时的放行策略 —— 点下去可能白烧材料或撞「本人」行，代价高于漏支援一次。本人行（按钮写「本人」、没有「支援 N 个」）需求读不出同样跳过。模拟器与 PC 统一走 OCR 读数（门槛 0.70，原图与颜色掩膜各按 2/3/4 倍率取候选，整串匹配后选最高置信度），不再分两套；历史字模不参与当前业务读数；数字识别的覆盖缺口见[待办与缺口](../TODO.md)。
- 请求按钮使用公共相对亮度测量（原 99.9 分位与门槛不变），不可测不判可点或已请求；支援行使用公共重复候选扫描，坏响应不当作空列表。今日支援上限读右上角「N/200」的已用点数，超过 170 收工（170 时再支援一次 +30 恰好到上限，仍可做）；读不出就跳过整个支援环节，不退回「照旧点」。整串满额模板只作历史回归判据，主流程不再依赖。里程碑搜整条进度带并核对角标形态。PC 花格模板不含持有数字。
- 支援成功奖励由本路线关闭，不能被全局守卫抢先关闭；只在本路线禁用相应守卫。
- 支援按钮与弹窗标题在模板未命中时按精确文字兜底。奖励标题使用兜底时，还需要前景正文「成功支援，已获得下列的奖励」或「完成骑士团每周任务，已发送下列奖励。」。骑士团签到弹窗同时识别「骑士团签到达成度奖励」和关闭点，读不到关闭点就停止输入。
- 资源支援等文字类锚点在 PC 上原样不过阈时可走类别级文字低通（仍用本路线阈值）。灰化按钮与「英雄传送奖励」标题保持原样判据，不靠低通判可点或判页。
- 「获得每周骑士团点数奖励」弹窗由全局守卫关闭，其两个锚点同样走类别级文字兜底：实机帧上原样只有 0.44/0.63，低于 0.80 阈值，守卫会整层漏掉并让每周任务页 45 秒超时。

<a id="危险边界"></a>
### 安全约束

- 支援不可撤销，同行、本人行、材料及覆盖层证据按当前规则检查；不把未见回执或按钮无变化当成功。待确认支援优先于列表滚动及每周奖励操作，只有支援奖励回执推进支援记录，不重发不可逆确认。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

正常链路已验，不同档位、额度与难辨数字仍需验证。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/evidence/knights_donation.py](../../games/epic7/evidence/knights_donation.py) · [games/epic7/global_popups.py](../../games/epic7/global_popups.py) · [games/epic7/knights_donation.py](../../games/epic7/knights_donation.py) · [games/epic7/knights_support_digits.py](../../games/epic7/knights_support_digits.py) · [games/epic7/modes.py](../../games/epic7/modes.py) · [tests/test_knights_donation.py](../../tests/test_knights_donation.py) · [tests/test_knights_donation_resume.py](../../tests/test_knights_donation_resume.py) · [tests/test_knights_support_digits.py](../../tests/test_knights_support_digits.py) · [tests/test_knights_donation_ocr_reading.py](../../tests/test_knights_donation_ocr_reading.py)

- [games/epic7/knights_donation.py](../../games/epic7/knights_donation.py#L684-L889)
- [games/epic7/knights_donation.py](../../games/epic7/knights_donation.py#L916-L1024)

