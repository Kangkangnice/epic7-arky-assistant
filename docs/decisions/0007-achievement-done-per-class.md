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

- 状态机初始记录第一分类；切换候选保存在 `_pending_switch`。只有 Runner 实际发出切换点击后的 `note_action_executed` 回调才更新 `_visited`、当前分类与切换计数。预览、动画帧变化及重复决策本身均不推进访问记录。
- 点击后原画面指纹未变时等待；四类访问记录齐全且当前页没有待领/升级动作时结束。不再使用独立的固定切换次数上限。
- 当前记录证明的是点击已经执行，而不是目标分类已得到独立的高亮确认。动画、延迟和点击未生效导致的错记仍缺独立复核证据；不得将该实现描述成所有分类均经正向画面验收。

## 依据与维护入口

实现：[achievement.py](../../games/epic7/achievement.py)（`_page_action`、`note_action_executed`、`_pick_class`、Runner 回调）。回归：[test_achievement.py](../../tests/test_achievement.py)（访问进度只由实际动作推进、四类完成、预览不推进）。

业务流程与当前技术约束：[成就领取](../maintenance/achievement.md)；具体问题：[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。历史方案和现场过程查 Git，不在本决策重复记录。
