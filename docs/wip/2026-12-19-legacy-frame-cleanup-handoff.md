---
route: 双端画布旧画布收尾与坐标迁移
status: in-progress
owner: 待接手（原执行：Kangkangnice / Codex）
started: 2026-12-19
next_step: 维护者确认新增工坊模板口径与实机验收后，从最新 main 建分支开始 1920×1080 参考坐标迁移
---

# 交接单：旧画布退役后的残留清理与参考坐标迁移

关联 Issue：#171「收敛双端画布与固定坐标，为安卓原生移植铺路」（仍保持打开，剩余工作见下）。
已完成并合并的两项：PR #174（默认原图取图、退役整屏补边，合并提交 `02cd8bd9`）与 PR #188（两条暂停路线对用户下线，合并提交 `95451d28`）。

## 一、前因后果

#171 的目标是把两端画布与固定坐标收敛，为后续安卓原生移植（#136）铺路，同时处理 PC 不同窗口尺寸的容纳问题（#163）。原定分阶段：先把双端重复的旧画布换算收口（阶段 A），再逐步让路线直接读原图（B/C），最后清理历史依赖（D）。

实际进展（2026-12-15 至 12-19）：

1. 主题分支 `refactor/171-legacy-frame-geometry` 累计 115 个提交，覆盖：共享几何模块、原图抓图入口、全部可选路线的原图状态机工厂、默认原图切换，以及删除运行期整屏旧画布生成。
2. 独立验收发现候选未收尾：最后一版提交有 4 处云端失败测试；候选基于 12-18 基线，落后主线 8 个提交（含 #184 模拟器 DPI 校验、#185 SSS 字形模板、#186/#187 主线场景页撤回）；本地全量另发现 2 处失败；多份文档仍写「默认入口未切换／仍用兼容画布」。
3. 验收期间提交的修复：
   - `9440a586` 合并主线，保留 DPI 校验与 SSS 字形模板，不恢复已退役几何常量；
   - `e70a947e` 对齐 4 处测试期望（每日任务 `run_mode` 变为 partial 绑定、模拟器抓图返回原生 1920×1080、材料分档测试替身增加 `mode` 参数、回大厅未知页改为先询问有界观赏唤醒再拒绝）；
   - `b1b007da` 补齐全量回归新发现 2 处：`legacy_controls.py` 登记工坊 4 个新模板字段的 VisualKind；`story_star` 未登记原图状态机时按提前拒绝断言；
   - `eeb97619` 同步文档默认取图口径（架构、跨端接入、画布验收清单与 17 份路线手册）。
4. PR #174 转为待审后：首轮云端全量因 45 分钟作业上限在约 80% 被取消；重跑同一提交通过（6624 通过、82 跳过、1575 子测试通过，34:44）。同提交 package-smoke、real-frame-probes、geometry-policy-trial 通过；vision-baseline 因 30 分钟上限被取消（同一候选前一提交通过）。20:11 合并为 `02cd8bd9`。
5. 用户要求把两条暂停路线对用户完全隐藏：新增 `OFFLINE_ROUTES` 并隐藏 UI/命令行/现状页/打包自检，PR #188 合并为 `95451d28`。

## 二、当前真实状态（截至 2026-12-19 晚）

### 已经做到的

- 双端横屏默认直接返回 1920×1080 原图；运行期不再合成 1982×1132 整屏补边画布。
- `main._build_runtime` 强制原图，传 `raw_landscape_capture=False` 直接拒绝；默认路线、预检、每日段间检查都走原图入口。
- 全部可选路线登记 `ModeSpec.build_content_machine`；`tests/test_default_raw_cutover_gate.py` 禁止默认运行重建整屏画布、禁止原图回退旧尺寸缩放。
- 动作落点仍按 1982×1132 参考坐标声明，在横屏 Runtime 装配处只换算一次（纵坐标减 52）；越界与补边落点拒绝下发。
- `survivor`、`story_star` 已从任务中心、`--mode` 选项、每日任务可选名单、`docs/STATUS.md`（22→20 条）和打包自检中隐藏；实现、测试与维护手册保留。
- 新增 7 张共享工坊模板（见「风险」中的待确认项）。

### 还没有做到的（本次交接的剩余工作）

- **参考坐标系仍是 1982×1132**：`core/frame_geometry.py` 的 `REFERENCE_SIZE`、`LEGACY_TOP=52`、`render_view`、`to_render_point`/`to_legacy_point`、`compatible_render_roi`、`render_roi_for_legacy_region` 等仍被路线与证据读取使用。
- **离线旧画布仍可显式生成**：`tools/legacy_frame_archive.py::embed_render_frame` 被 `tools/frame_geometry_check.py`、`battle_return_probe.py`、`lobby_battle_acceptance.py`、`regression_scope.py` 引用。
- **窗口层旧坐标接口仍在**：`core/window.py`、`core/pc_window.py` 保留旧坐标 `click`/`swipe` 包装（默认路线已走 `click_content`/`swipe_content`）。
- **历史测试与素材**：183 个测试文件引用 `legacy_frame_archive`；`tests/fixtures` 共 628 张 PNG，多为 1982×1132 旧画布归档；部分历史帧在旧补边区有非零像素，不能无损还原成 1920×1080。
- **文档与注释**：20 份现行文档共 65 行仍出现「旧画布／兼容画布／补边／1982」（`docs/howto/frame_geometry_acceptance.md` 33 行、`docs/ARCHITECTURE.md` 9 行、`docs/PC_TEMPLATE_MIGRATION.md` 4 行、`docs/TEMPLATE_CAPTURE.md` 2 行、决策 0009 2 行、`docs/INCIDENT_TRIAGE.md` 1 行，其余路线手册各 1 行左右）；非测试非工具生产代码约 20 个文件仍有兼容说明或旧坐标术语。
- **实机验收**：默认原图切换后的真机输入闭环（PC/模拟器触控、拖拽、返回键、多显示器、前台模式）未执行。

## 三、风险与待确认项

1. **新增 7 张共享工坊模板与「模板素材不得新增」口头红线冲突（需维护者决定）**
   - `games/epic7/templates/craft_equipment/` 新增：`qty_10_unselected.png`、`hunt_azimanak_icon.png`、`hunt_banshee_icon.png`、`hunt_caides_icon.png`、`hunt_dragon_icon.png`、`hunt_golem_icon.png`、`slot_level_glyph.png`。
   - 用途：默认原图工坊状态机确认数量档位（「1 已选中」+「10 未选中」，且未命中「10 已选中」）、五个讨伐页签选中状态与布局、六张部位卡片的金色等级字形与青色描边。
   - 来源：归档实拍裁切，记录在 `docs/maintenance/craft_equipment.md`；均为共享模板，不是 PC 专属模板，故不违反决策 0009 的「PC 模板冻结」字面，但违反更严的「素材不新增」口径。
   - 若维护者不接受：需改用 OCR／形状／色块等无新增素材方案并回归，或撤回工坊原图默认入口；不可只删图留代码（会让 `craft_equipment` 原图路径启动即报错）。

2. **坐标迁移不能批量替换 1982→1920**
   - 模板/搜索区/固定落点在 1982×1132 标定；跨顶边/右边的搜索区依赖补边保持搜索窗口尺寸与匹配分母。直接减 52 会改变窗口大小、相关匹配分数、模板竞争和阈值边界。
   - 正确做法：逐路线、逐锚点回放新旧结果一致（判页、候选、落点、回执、回家、反例）；只有经证据确认受影响的锚点才重新校准，禁止为过测试降阈值。
   - 历史帧在补边区有非零像素的样本不能无损转成原图，必须单列，不可假装等价。

3. **真机验收缺口**
   - #174 与 #188 的通过均为离线回放与 CI，不是实机。默认取图口径已改变；触控/拖拽坐标边界、返回键、PC 前台/后台、多显示器、DPI 变化仍未验收。
   - `docs/howto/frame_geometry_acceptance.md` 是候选期的对照清单，部分表述已随默认切换更新，但完整实机清单需按新坐标验收重做。

4. **两条下线路线仍有旧依赖**
   - `survivor`、`story_star` 被 `OFFLINE_ROUTES` 隐藏，但它们的代码、测试仍按旧参考坐标与旧画布回放，且没有原图状态机（强行从命令行或旧会话启动会在启动前被拒绝）。
   - 恢复上线时必须：从 `OFFLINE_ROUTES` 移除并同步 `PAUSED_ROUTES`/`PC_READY_ROUTES`/界面说明；迁移到新坐标并补原图入口；重新实机验收。也可在清理时直接删除其休眠实现与测试，避免留下未迁移的两套旧坐标代码。

5. **CI 超时属于设施波动，需按提交重跑确认**
   - `tests.yml` 的 pytest 作业上限 45 分钟；改共享模块触发全量模式时，本次实测一次 41:50 达到约 80% 被取消，重跑同一提交 34:44 通过。
   - vision-baseline 工作流有 30 分钟上限，部分提交会因耗时被取消（同候选前一提交曾通过）；不要把 cancelled 当业务失败，也不要为此修改 workflow 时限来规避。
   - 判断依据必须是当前 HEAD 的检查结果与完整日志；本地全量约 60 分钟，只适合作为补充证据。

6. **回滚方式**
   - 默认原图切换已删除旧画布生成，且 `raw_landscape_capture=False` 被强制拒绝，不能靠开关回退；需要回退时只能 revert 合并提交 `02cd8bd9`（或恢复旧生成路径与默认开关）并重跑回归，成本较高。后续坐标迁移不要一步跨太大，保持每批可独立回退。

7. **其他未合并的旧草稿**
   - PR #179（删除支线停用的期次主页固定落点，引用 #171）仍是独立草稿，不在本次合并范围内；合并前需重新核对主线现状，不要当作 #171 的剩余部分默认并入。

## 四、未来计划（建议按阶段拆 PR）

1. **短期待决策与验收**
   - 维护者确认 7 张共享工坊模板去留。
   - 在 PC 与模拟器各补一次默认原图入口的实机最小验收（大厅→进入某路线→一次点击/一次拖拽→回大厅；含 PC 后台与前台各一次，窗口移动后再试一次）。
2. **阶段 1：参考坐标迁移准备（不改阈值）**
   - 盘点全部 `REFERENCE_SIZE`/`LEGACY_TOP`/旧区域声明及跨边搜索区，分类为「窗口内」「跨顶边」「跨右边」「整宽覆盖」。
   - 为每类给出内容坐标等价声明；写回放工具比较改前/改后（页面、候选、分数、落点、回执）。
3. **阶段 2：坐标口径切换**
   - 证据档案、固定落点、拖拽端点、OCR 区域、全局弹窗守卫、诊断坐标域统一改为 1920×1080；输入侧移除 y-52 换算；删除旧坐标 `click`/`swipe` 包装。
   - 每路线一批 PR，逐批等价回放 + 负例（错页、遮挡、越界、未知页）通过后才继续。
4. **阶段 3：离线工具与素材迁移**
   - `frame_geometry_check`、`battle_return_probe`、`lobby_battle_acceptance` 改新坐标；
   - 628 张夹具中用无损裁切可转的转成 1920×1080，补边区有非零像素的历史帧单列归档或退出常规回归；
   - 测试断言改内容坐标，删除对 `legacy_frame_archive` 的依赖。
5. **阶段 4：文档与注释收尾**
   - 重写 `docs/ARCHITECTURE.md` 坐标章节、`docs/TEMPLATE_CAPTURE.md`、`docs/PC_TEMPLATE_MIGRATION.md`、`docs/howto/frame_geometry_acceptance.md`（改为新坐标验收或退役）；
   - 用新决策 supersede 0009 中「继续使用 1982×1132 业务画布」的条款；更新 `docs/INCIDENT_TRIAGE.md` 的 `legacy_canvas_px` 说明与各路线手册措辞；
   - 清理生产代码注释/docstring 中旧画布、补边、减 52 的当前时态描述。
6. **阶段 5：物理删除与关闭 #171**
   - 删除 `REFERENCE_SIZE`/`LEGACY_TOP`/兼容裁图/旧工具与遗留夹具；全量本地与云端测试、打包自检、双端实机验收全部通过后关闭 #171。
   - 结束时删除本交接单；仍有效的结论写回决策、架构文档与路线手册。

## 五、下一个人第一步

1. 先在 issue #171 与维护者确认：7 张工坊模板去留、是否先做实机最小验收、坐标迁移排期。
2. 从最新 `main`（应包含 `02cd8bd9`、`95451d28`）新建独立分支，先只做「参考坐标盘点」：列出所有 `REFERENCE_SIZE`/`LEGACY_TOP`/旧区域声明及跨边区域，不改变任何阈值与行为，提交盘点结果供评审。
3. 参考命令（仓库父目录执行，使用项目固定 Python 3.13.14）：

```powershell
python -m pytest -q auto_game_unified/tests/test_default_raw_cutover_gate.py
python -m pytest -q auto_game_unified/tests/test_docs_index.py auto_game_unified/tests/test_status_doc.py
```

## 六、坑（试过/已确认的教训）

- 把旧画布常量设为 0 或只删运行期生成函数并不可行：历史/诊断读取、测试夹具与部分跨边搜索仍需要原参照尺寸；必须逐层拆。
- 用「把 1920 画面直接当 1982 画布」平移坐标会错位 52 像素，且无报错地误点；已由 `test_default_raw_cutover_gate.py` 拦住默认流程，不要绕过该测试。
- 候选期云端全量超时不是测试失败，先看日志末尾 `passed/failed` 的实际结果再决定是否重跑。
- 工坊新模板不补会直接让原图工坊在 `select-hunt`/`select-slot`/数量确认处报「无法确认状态」；看不到识别异常就删模板会制造启动失败。
- 不要直接把 `survivor`/`story_star` 从 `MODE_SPECS` 或 `catalog.ROUTES` 整条删掉来「隐藏」：会破坏旧会话加载、目录测试、回归与未来恢复；现已用 `OFFLINE_ROUTES` 过滤。

## 七、证据与入口索引

- 合并提交：`02cd8bd9`（PR #174，默认原图取图与退役整屏补边）、`95451d28`（PR #188，暂停路线下线）。
- 回归门：`tests/test_default_raw_cutover_gate.py`。
- 关键实现：`main.py::_build_runtime`、`core/frame_geometry.py`、`core/window.py`、`core/pc_window.py`、`tools/legacy_frame_archive.py`、`desktop/catalog.py`、`games/epic7/modes.py::OFFLINE_ROUTES`。
- 文档：`docs/ARCHITECTURE.md`、`docs/PC_TEMPLATE_MIGRATION.md`、`docs/howto/frame_geometry_acceptance.md`、`docs/maintenance/craft_equipment.md`。
- Issue：#171（总项）、#136（安卓原生移植）、#163（PC 1080P 窗口容纳）。
