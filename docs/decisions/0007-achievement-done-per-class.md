---
status: accepted
date: 2026-11-08
deciders: 用户拍板（"前 4 个的结束标志是红点都没了 + 升级按钮没有 + 全部领取也没有"）、AI 执行
supersedes:
superseded_by:
---

# 0007 成就领取按分类处理，不以红点作为完成依据

## 决策

红点只能帮助选择优先检查的分类，不能证明没有可领成就或待升级效果。四个分类都必须纳入本轮检查；优先领取当前分类的奖励，其次处理效果升级，再选择尚未访问的分类。

## 当前落地与限制

- 状态机在实际高亮可读的当前分类登记起点；切换候选保存在 `_pending_switch`。Runner 发出相符的切换点击后，`note_action_executed` 只标记已发送，仍须确认目标分类高亮才更新 `_visited`、当前分类和切换计数。预览、动画帧变化或重复决策本身均不推进访问记录。
- 四类访问记录齐全且当前页没有待领/升级动作时结束；未确认目标高亮时不登记访问。切换仍只选择未访问分类，无独立的固定切换次数上限。
- 访问记录证明已取得目标分类高亮证据，不证明领取奖励到账。领取/升级汇总是实际决策次数，交易结果、转场和双端完整实机验收仍按各自证据边界核对。

## 依据与维护入口

实现：[achievement.py](../../games/epic7/achievement.py)（`_page_action`、`note_action_executed`、`_pick_class`、Runner 回调）。回归：[test_achievement.py](../../tests/test_achievement.py)（发送动作与目标高亮分别确认、四类完成及预览不推进）。

业务流程与当前技术约束：[成就领取](../maintenance/achievement.md)；具体问题：[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。历史方案和现场过程查 Git，不在本决策重复记录。
