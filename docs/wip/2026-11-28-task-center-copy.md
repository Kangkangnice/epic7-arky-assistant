---
route: 任务中心文案与设置优化
status: in-progress
owner: lead（DSH）
started: 2026-11-28
next_step: 本地候选包和正式定向门禁已通过，合并时归档此交接。竞技场与世界首领战的资源消耗验收按各自待办单独跟踪。
---

# 交接单：亚卡助手桌面端任务文案与设置优化（2026-11-28 确认稿）

> **这份文件是「进行中」的临时凭证，不是长期文档。**
> 合并进 main 后删除；实施过程写进提交信息或 PR，仍适用的结论写回 docs/UI_COPY_STYLE.md、
> docs/USER_GUIDE.md 与对应路线维护手册。

## 一、现在做到哪一步

确认稿要求的玩家文案、设置分组、参数联动、风险提示与已结束活动置灰均已落到工作区；
真实 Windows Qt 截图 8 张已生成。定向回归全部通过：文案/设置 58 passed + 12 subtests，
桌面交互专项 10 passed，桌面/控制器/竞技场合并回归 **129 passed + 16 subtests**。

**接手时尚未完成**：正式门禁、候选包和真实游戏实跑。工作区尚未提交。另有一条**不属于本任务**的
未提交改动线（跨端视觉迁移）混在同一工作区，提交时必须逐文件暂存。

## 二、已经改了什么

| 文件 | 改了什么 / 为什么 |
|---|---|
| `desktop/catalog.py` | 21 条路线说明按确认稿重写；四组分组说明重写；新增默认使用说明、注意事项与强调短语表；`RouteInfo.selectable` 与「已结束」显示名；删除已确认删除的次数、体力单价、启动页等冗余说明。 |
| `desktop_qt/app.py` | 任务说明区默认显示「任务使用说明」并加「使用说明」返回按钮；富文本真正加粗「注意事项」与不可逆风险；已结束活动卡片/勾选/次数/设置全部置灰；整组计数排除已结束项；详情卡与窄屏计划卡收紧布局。 |
| `games/epic7/route_options.py` | 竞技场十项按「基础设置 / 玩家对战偏好 / 资源设置」三段；名称、说明与确认稿对齐；新增 `disabled_when`；社区、装备制作、体力、刷书签、宠物等说明同步。 |
| `desktop_qt/route_options_dialog.py` | 设置弹窗分段标题；NPC 模式下玩家偏好整行置灰并显示「以下设置仅适用于玩家对战」；开关与上限整行联动；生命之叶 0 提示、装备出售/萃取动态红色警示；按项数自适应弹窗高度。 |
| `games/epic7/arena.py` | 玩家积分偏好与英雄名单只在玩家对战页生效；显式 NPC、自动切换 NPC、以及切回玩家失败的那一轮不再套用玩家偏好；补快照字段与回归测试。 |
| `desktop/controller.py` | 已结束活动不能单选、整组选、旧会话载入或执行计划启动；按路线跳过并提示；活动剧情仍可单独运行。 |
| `tests/test_task_center_copy.py` | 新增确认稿逐字回归：21 条说明、4 组说明、全局说明、强调短语、全部设置项名称/默认值/说明/选项/范围/分段。 |
| `tests/test_desktop_catalog.py`、`tests/test_ui_copy_style.py`、`tests/test_v65_desktop_window.py`、`tests/test_desktop_controller.py`、`tests/test_arena_runner.py` | 旧断言按确认稿更新；补设置分组、NPC 置灰、名单保留、开关联动、已结束活动、使用说明默认与加粗等用例。 |
| `docs/UI_COPY_STYLE.md`、`docs/USER_GUIDE.md`、`docs/maintenance/arena.md`、`docs/STATUS.md` 等 | 说明体结构改为「首句 + 按需分点 + 可选注意事项」；手册更新已结束活动与设置分组；竞技场维护手册改新界面标签；STATUS 已用 `gen_status` 重新生成。 |
| 企鹅改名相关 | `games/epic7/modes.py`、`penguin_purchase.py`、证据、打包/工具/文档统一为「企鹅购买」；内部 `penguin_purchase` 标识不变，统计行保留旧名迁移替换。 |

## 三、与确认稿的差异

1. **竞技场金币刷新 / 天空石购旗**：确认稿写「需在设置中开启」，实际代码没有
   `arena_refresh_gold.png` 与 `skystone_ticket_offer.png` 两张报价/选中态模板，
   `arena.py` 在缺图时不会执行对应动作。为避免界面说明与实际行为不一致，
   任务说明与设置项保留「暂不支持，开启后将安全停止」，选项文字带「（暂不支持）」。
   维护手册 `docs/maintenance/arena.md` 与 TODO 也早已这样记。
   本次保留现有提示。实现这两个消耗分支需按竞技场待办单独取证、开发与验收。
2. **注意事项标题**：确认稿用「注意事项」，实现统一采用它，不再用旧的「注意：」；
   相关结构测试与 `docs/UI_COPY_STYLE.md` 已同步。
3. **分组说明不再列路线名单**：确认稿没有名单；路线由任务卡片呈现。旧测试
   「分组说明必须列全路线」已改为「说明不重复列名单」。
4. **世界首领战「默认使用第一个辅助队伍」**：代码只点「组成战斗队伍」，没有显式
   选择队伍；夹具 `tests/fixtures/epic7_world_boss/team_select.png` 显示第一支队伍默认高亮。
   当前文案改为「沿用游戏当前选中的辅助队伍，并通过游戏内的自动配置功能编队」。
5. **已结束活动**：只保留简短历史 + 「当前活动已结束，暂不可使用」；旧启动页/互斥/
   不消耗道具等长说明按确认稿删除。卡片显示「活动（已结束）」，不可勾选。

## 四、验证记录（实际执行）

在 `D:\AI\codex\auto_game\auto_game_unified`，Python 为 `D:\AI\codex\auto_game\.venv\Scripts\python.exe`：

1. 文案与设置定向：
   `pytest tests/test_task_center_copy.py tests/test_desktop_catalog.py tests/test_ui_copy_style.py tests/test_route_options.py -q`
   → **58 passed, 12 subtests passed**（15.34s）。
2. 桌面交互专项：
   `pytest tests/test_v65_desktop_window.py -q -k "community_disappears or arena_options_are_grouped or arena_npc_switch or switch_options_grey or usage_detail_is_default or event_group_emphasises or selecting_activity_story or stamina_limit_zero or craft_tidy_warning or expired_event_tile"`
   → **10 passed, 17 deselected**（160.42s）。
3. 桌面 / 控制器 / 竞技场合并回归：
   `pytest tests/test_v65_desktop_window.py tests/test_desktop_controller.py tests/test_task_center_copy.py tests/test_desktop_catalog.py tests/test_ui_copy_style.py tests/test_route_options.py tests/test_arena_runner.py -q`
   → **129 passed, 16 subtests passed**（1122.47s）。
   ⚠️ 该轮跑得慢是因为工作区另有一个不属于本任务的 `report_anchor_ledger --workers 16`
   （19:46 启动，PID 27012/36412）占满 CPU；不是用例挂死。
4. `python -m auto_game_unified.tools.gen_status` → 已重写 `docs/STATUS.md`。
5. 未执行：全仓 pytest/`tools/check.py` 正式门、打包、真实游戏资源消耗任务、PC/模拟器实跑。
   未实机验证的世界首领战默认队伍选择、竞技场真实扣费与回执仍是遗留风险。

### 续做验证

- 已重新生成并检查 Windows Qt 截图，包括 860 × 560 的完整执行计划首行。
- `tools/check.py --files` 的编译阶段通过。全仓 Ruff 报告 `tools/report_anchor_ledger.py` 中四处 B905，属于锚点台账工作线。任务中心涉及的 Python 文件通过定向 Ruff。
- 扩展回归有 221 项通过、66 个子测试通过，唯一失败是仍要求「第一个辅助队伍」的旧断言。已同步断言，文案和文档回归 57 项通过，最终布局与设置专项 9 项通过。
- 已清除锚点台账的 4 处 Ruff 报错，显式校验配对长度。台账专项 13 项通过。
- 正式定向门禁通过。编译、全仓 Ruff、mypy 均通过，36 个测试文件合计 806 项和 268 个子测试通过。ADB 与环境检测另有 43 项通过。
- Windows 免安装候选包 `亚卡助手-免安装版-0.1.0.zip` 已生成。ZIP 完整性和 SHA256 已校验，解压 EXE 自检确认 21 条路线模板均可加载，冻结 worker 正常结束与安全停止均通过。
- 已从解压的 EXE 实际打开任务中心、竞技场设置、世界首领战说明和活动列表。860 × 560 窄窗口完整显示「活动剧情 自动跑完」，已结束活动保持置灰，MuMu 游戏实机的环境检测与截图通过。证据见截图目录的 `frozen-*.png`。
- 此次检查未启动会执行游戏操作的自动化路线。竞技场和世界首领战的资源消耗与战斗闭环仍按各自路线验收记录管理。

## 五、截图（真实 Windows Qt，不是拼图）

目录：`ui-verify-20261128/task-center-copy-20261128/`

- `01-任务中心-默认使用说明-1180x800.png`
- `02-英雄合成-不可逆风险-1180x800.png`
- `03-竞技场设置-玩家对战-基础分组.png`（680x800）
- `04-竞技场设置-NPC置灰与提示.png`（680x800）
- `05-装备制作设置-出售风险提示.png`（680x432）
- `06-主线设置-生命之叶不限提示.png`（680x368）
- `07-活动分组-已结束置灰与互斥.png`
- `08-任务中心-使用说明-860x560.png`

抓图脚本 `capture_task_center.py` 使用 `QT_QPA_PLATFORM=windows`、真实 `QApplication`、
`msyh.ttc` 字体与 `window.grab()`；未使用 Qt offscreen 或设计稿。

## 六、下一个人第一步

准备提交时只暂存本任务的改动：

```powershell
cd D:\AI\codex\auto_game\auto_game_unified
# 只暂存本任务文件，避开 docs/VISION_ROLLOUT.md、diagnostics/、test_anchor_ledger.py 等另一条工作线
git add desktop/catalog.py desktop/controller.py desktop_qt/app.py desktop_qt/route_options_dialog.py \
        games/epic7/route_options.py games/epic7/arena.py games/epic7/modes.py \
        games/epic7/penguin_purchase.py games/epic7/pet_adoption.py \
        games/epic7/evidence/penguin_purchase.py games/epic7/evidence/pet_adoption.py \
        games/epic7/craft_equipment.py tests/test_task_center_copy.py \
        tests/test_desktop_catalog.py tests/test_ui_copy_style.py tests/test_v65_desktop_window.py \
        tests/test_desktop_controller.py tests/test_arena_runner.py \
        docs/UI_COPY_STYLE.md docs/USER_GUIDE.md docs/maintenance/arena.md docs/STATUS.md
# 再按仓库钩子跑门禁（不要 --no-verify）
```

全量回归按 `CONTRIBUTING.md` 的「手工全量测试」命令执行；若仍被 WorkBuddy 的批量删除保护
干扰，以 `--junitxml` 的结果为准，不要只看退出码。

## 七、坑（试过但没用的）

- **不要恢复「注意：」或分组里的路线名单**：确认稿已删；旧测试正是靠分组名单才假通过
  「切换后端仍显示社区路线详情」，现已改为显示分组说明。
- **不要在 `desktop_qt/app.py` 里用字符串匹配风险词加粗**：前一轮曾用
  「不可撤销 / 暂不支持 / 仅支持国服」词表整行加粗；现改为 catalog 的
  `ROUTE_EMPHASIS` / `GROUP_EMPHASIS` 精确短语，避免误伤与 Markdown 星号。
- **设置弹窗不要固定 720 高**：竞技场十项会切掉第三段，三项路线又留下大片空白；
  现按项数 240 + 64×项数 + 28×分段计算，封顶 800。
- **已结束活动不要只靠「置灰」**：控制器还必须在 `apply_session` /
  `resolve_plan` / `select_group` 三处过滤，否则旧会话或计划仍会启动。
- 860 × 560 下的执行计划裁字已复现并修复。Windows Qt 截图第 08 张可见完整的「活动剧情 自动跑完」。
- 另一个 `report_anchor_ledger --workers 16` 进程会拖慢所有 Qt/pytest 验证；
  看到 18 分钟一轮先查 CPU，不要误判为测试挂死。
