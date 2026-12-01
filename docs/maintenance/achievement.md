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
    C -->|是| D["领取奖励并关闭弹窗"]
    D --> R4(["返回 ①"])
    C -->|否| E{"有效果升级?"}
    E -->|是| F["领取效果升级奖励"]
    F --> G["确认升级或跳过剧情"]
    G --> R8(["返回 ①"])
    E -->|否| H{"已查看全部分类或达到切换上限？"}
    H -->|否| I["优先查看未检查且有红点的分类"]
    I --> R11(["返回 ①"])
    H -->|是| J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 优先全部领取，再处理效果升级及相关剧情。逐个查看四个分类，优先尚未查看且有红点的分类；全部查看或达到切换上限时结束。红点消失不代表奖励领完。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 弹窗判在成就页之前；全部领取亮/灰用紧贴按钮的绿亮像素占比区分。角标用颜色和填充比，分类按位置而非账号相关名称识别。导航与路线共用标题；入口避开会变的角标。
- 一帧只计算一次（_frame_key 缓存），当前无可领取、无升级时记入 _visited，不反复点已选分类。升级剧情复用主线跳过素材。接力调用状态机 observe_page。

<a id="危险边界"></a>
### 安全约束

- 领取优先于效果升级；访问记录或切换上限不等于四类均有独立成功回执。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

无奖励的四分类检查已验，各分类实际领奖与声望升级仍需验证。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[desktop/catalog.py](../../desktop/catalog.py) · [games/epic7/achievement.py](../../games/epic7/achievement.py) · [games/epic7/evidence/achievement.py](../../games/epic7/evidence/achievement.py) · [games/epic7/navigation.py](../../games/epic7/navigation.py) · [games/epic7/template_paths.py](../../games/epic7/template_paths.py) · [tests/test_achievement.py](../../tests/test_achievement.py) · [tests/test_safety_fail_closed.py](../../tests/test_safety_fail_closed.py)

- [games/epic7/achievement.py](../../games/epic7/achievement.py#L284-L420)

