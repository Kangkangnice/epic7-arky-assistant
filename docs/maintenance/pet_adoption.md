# 宠物领养

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

免费领养宠物并按设置查看、购买宠物用品。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/pet_adoption.svg)

[放大查看](../flowcharts/assets/pet_adoption.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入宠物屋"]) --> B["查看领养选项"]
    B --> C{"可以免费领养？"}
    C -->|是| D["免费领养宠物"]
    C -->|仅付费| E["退出领养页面"]
    C -->|无法确认| X(["异常停止任务"])
    D --> E
    E --> F["① 查看宠物用品"]
    F --> G{"有设置购买且可买的用品？"}
    G -->|有| H["购买宠物用品"]
    H --> R10(["返回 ①"])
    G -->|无| I[["返回大厅"]]
    I --> J(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 每日只免费领养一次，不花领养券；无免费额度则跳过。即使不开购买也查看商店底部三种用品。饲料每周3次，两种玩具各每周1次，两个购买开关默认关闭；不买商店上半部领养券。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="亮态购入2026-11-16-补采后接线"></a>
<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 免费须同时确认「免费」按钮和免费额度文案。识别已有「可免费领养！」及明确的「可免费领养 1/1！」，付费券图标不足以证明免费额度已用完。证据冲突等待或停止。领养结果页关闭后再关闭底层领养弹窗，禁止点击再领养。
- 用品用商品名定位同行按钮，冷却文案只取「后可购买」兼容小时/天；确认框只接受 pending_buy 对应的本路线订单。每行每轮只买一次。覆盖层优先，底层商店与小屋须明确排除覆盖层；点击关闭仅定位。双端共用严格原样观察，新旧确认框模板全部测量，候选冲突或缺测不授权点击。冷却和商品名采用有界重复目标扫描，未知不视为可买或已完成；免费判据未知不得记成已领完。

<a id="危险边界"></a>
### 安全约束

- 未授权的商品、付费领养、未知确认框不得操作；扣费确认框不支持开局接力。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

免费领养与不可购买状态退出有验证；目标候选下亮态用品购买、限购及资源回执待复验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

### 源码与回归

[games/epic7/evidence/pet_adoption.py](../../games/epic7/evidence/pet_adoption.py) · [games/epic7/pet_adoption.py](../../games/epic7/pet_adoption.py) · [tests/test_pet_adoption.py](../../tests/test_pet_adoption.py)

- [games/epic7/pet_adoption.py](../../games/epic7/pet_adoption.py#L383-L610)

