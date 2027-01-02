# 成就领取

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

查看各成就分类，领取奖励并处理效果升级。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/achievement.svg)

[放大查看](../flowcharts/assets/achievement.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入成就页"]) --> B["① 查看当前分类"]
    B --> C{"可以全部领取？"}
    C -->|是| D["提交领取，处理奖励弹窗"]
    D --> R4(["返回 ①"])
    C -->|无绿色授权或未定位| E{"有效果升级？"}
    C -->|颜色判据未知| X(["停止并留证"])
    E -->|是| F["领取效果升级奖励"]
    F --> G["确认升级或跳过剧情"]
    G --> R8(["返回 ①"])
    E -->|否| H{"已查看全部分类？"}
    H -->|否| I["优先查看未检查且有红点的分类"]
    I --> R11(["返回 ①"])
    H -->|是| J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 优先全部领取，再处理效果升级及相关剧情。逐个查看四个分类，优先尚未查看且有红点的分类；全部查看后结束。红点消失不代表奖励领完。全部领取按钮仅在绿色占比达到阈值且定位成功时点击；状态无法测量时停止。其余依次检查效果升级及未访问分类；切换后须确认目标分类高亮才登记访问。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 弹窗判在成就页之前；两端复用模拟器流程：先用公共 HSV 测量紧贴按钮绿亮像素占比，达到门槛时定位按钮；只在定位成功时提交领取。完整区域不可测时停止；没有成功定位领取动作时不生成领取决策，继续按现行流程检查效果升级与分类。决策次数不证明实际到账。角标用颜色和填充比，分类按位置而非账号相关名称识别。导航与路线共用标题；入口避开会变的角标。
- 以实际高亮确定起始分类，只挑未访问分类。Runner 发出切换后，等到目标分类高亮才登记访问。在原分类仍高亮时，既有重试窗口只允许再选同一目标。四类均巡检后结束。升级剧情复用主线跳过素材，接力调用 `observe_page`。
- 锚点模板未命中时按精确文字兜底（奖励标题、弹窗关闭等），两端同一套；「全部领取」用有效绿色占比判定是否可领；未知不视为不可领。

<a id="危险边界"></a>
### 安全约束

- 领取优先于效果升级。分类访问以目标高亮为证据，领取与效果升级汇总的是已生成的决策次数，不证明实际奖励到账；动作转场、弹窗及分类访问仍分别按对应证据验收。动画变化不增加访问次数。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

离线回归覆盖画面变化下切换进度不虚增；有奖励时逐分类实际领取及声望升级仍待实机验证。

原图候选沿用原有锚点、颜色阈值和分类回执规则。双端离线从大厅导航或页内接力，核对领取、关闭奖励框、三次分类切换及收尾的动作、坐标与旧图一致；样本包含真实录制的领取和奖励弹窗、带合成分类高亮的录制灰页，不等于双端连续实机。

### 源码与回归

[desktop/catalog.py](../../desktop/catalog.py) · [games/epic7/achievement.py](../../games/epic7/achievement.py) · [games/epic7/evidence/achievement.py](../../games/epic7/evidence/achievement.py) · [games/epic7/navigation.py](../../games/epic7/navigation.py) · [games/epic7/template_paths.py](../../games/epic7/template_paths.py) · [tests/test_achievement.py](../../tests/test_achievement.py) · [tests/test_safety_fail_closed.py](../../tests/test_safety_fail_closed.py)
