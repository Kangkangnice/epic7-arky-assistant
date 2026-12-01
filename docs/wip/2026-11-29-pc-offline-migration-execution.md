---
route: PC 共享素材离线迁移
status: in-progress
owner: 任务执行 Agent 与验收 Codex
started: 2026-11-29
next_step: 第一批离线验收通过（见 §17）。按 §18 补齐共有路线与每日组合，交 Codex 独立验收。
---

# PC 共享素材离线迁移执行单

**目标**　把模拟器能执行、PC 有对应玩法的路线接到正常 PC 入口。沿用模拟器的素材、状态机、设置和安全边界。先让每条路线的默认流程在离线回放中形成闭环，再逐步补齐变体与可选分支。

**实现边界**　保留 PC 的截图、坐标和输入后端。共享识别继续使用 `games/epic7/templates/`、`core/matcher.py` 和 `games/epic7/shared_text.py`。业务回执继续由原路线判定。执行阶段使用仓库已有画面与测试，无需打开游戏或由用户提供素材。

**场景归属**　默认两端共用页面、控件和业务转场规则。某一端独有的现存样本只说明采集范围。确认样本属于同一业务流程后，按实际页面、入口、进度和控件状态补共享用例，两端都运行。评估平台专有分支时，须有同一区服、对应版本、相同活动期次、账号进度、入口和设置下的可复现对照。当前缺对照时记录「适用条件待确认」，继续推进已有场景的离线迁移。

**项目环境**　Windows、PowerShell、Python、pytest、OpenCV 和 PySide6。仓库是 `D:/AI/codex/auto_game/auto_game_unified`，运行命令从父目录 `D:/AI/codex/auto_game` 执行。

## 1. 范围和阶段完成标准

| 情况 | 本阶段怎么处理 |
| --- | --- |
| 模拟器已能跑、PC 有对应玩法 | 全部进入清单。默认入口、业务结果、计数和合法终点沿用模拟器合同。结合已有正例及相邻安全反例，按路线交付。 |
| 同一路线还有少见画面或设置组合 | 原设置名、默认值、开关与资源上限继续生效。把未验组合记到该路线后续项，写出条件、缺失证据和实际行为。可选分支暂缺时保留原防护并给出可理解的拒绝原因。 |
| 未覆盖的是默认业务或必需安全分支 | 该路线仍待修。默认就会遇到的付费确认、误点防护、收尾等缺失，不能记为默认流程完成。原合同明确允许的无资源、空列表等停止，需要有对应正向画面证据。 |
| PC 缺对应玩法 | 从本轮 PC 交付范围排除并写明依据。社区签到 `community` 属于国服模拟器。活动到期按现有活动状态处理，一次账号没触发不能作为平台排除依据。 |
| 主线补星 `story_star` | 现有 PC 特例，保留卡片并置灰，跳过本轮迁移。复用现有 `PAUSED_ROUTES`。普通主线 `story` 照常迁移。将来给模拟器增加补星时可参考保留的状态机和选卡逻辑。 |

一条路线达到**离线阶段完成**的条件：PC 正常入口装载共享素材，在既有场景上从规定起点走到默认业务结果和合法终点，现有关键安全反例通过，模拟器回归通过。阶段完成可以单条交付，已知限制留在路线台账供后续维护。对外发布的支持状态按仓库业务验收规则另行核对。

## 2. 已有基础和执行规则

- `resolve_template_dir(base, "pc")` 已默认关闭所有 `pc/` 覆盖。现有 17 条路线测试只覆盖装配，里面替换了 Runner、入口导航和收尾。保留这组测试作为取图护栏，新增的场景回放另写。 [已有关图回归](../../tests/test_shared_pc_routes.py)
- 在 15:11 的 11 项 PC 任务中，成就领取实领 1 次并回大厅，竞技场实打 1 胜后安全取消了不可确认的购旗，世界首领战验证了次数耗尽。主线与捐赠卡在奖励回执，五条路线卡在三个大厅入口，刷书签消费保护拦截。工作区日志 `runtime_logs/desktop_worker.log` 第 19323 行记录了该次汇总。
- 一次只接一个任务或一批明确的路线。先看 `git status --short` 和目标文件的现有改动，沿当前工作区继续。若目标文件正在被别人编辑，交回文件冲突与已产出的测试证据，保留对方修改。
- 执行任务里的测试命令前，先在同一窗口复制第 7 节第一段 PowerShell，初始化运行目录和 `Invoke-OfflinePytest`。
- 改识别、点击或转场前按仓库要求阅读规则。用已有素材写复现测试，看到预期的红灯，再使用最小的共享补丁。同步跑来源、遮挡、同名、灰态和回执反例。 [贡献指南](../../CONTRIBUTING.md) · [PC 接入指南](../PC_TEMPLATE_MIGRATION.md#3-一句话移植到-pc) · [路线开发与验收](../howto/route_change.md) · [架构](../ARCHITECTURE.md) · [转场契约](../TRANSITION_CONTRACTS.md)
- 同一个控件匹配失败时，依次核对有效帧、统一画布、搜索区域、前景遮挡、控件状态和转场时机。定位到具体原因后再改共享判据。两端业务与识别代码按页面和状态分支，Windows 截图与输入差异在窗口后端处理。
- 运行模板、离线回放和变体全部使用已有文件。变体在内存生成。历史 `pc/` 模板可保留原样供历史回归，生产入口和新迁移用例继续禁用。禁止新建、复制或转存 PC 图片，禁止降低全局阈值、补猜坐标、跳过安全断言来过测试。
- 仅在测试进程内把截帧、点击、计时和外部通知换成离线实现。执行者的任务不包括 `--live`、真实窗口输入、资源消耗、打包或发布。`docs/STATUS.md` 如因状态来源变动需更新，使用生成器。

## 3. 任务 0　主线补星置灰

**执行者可改**　`desktop/catalog.py`、`desktop/controller.py`、`desktop_qt/app.py` 与 `tests/test_desktop_controller.py`、`tests/test_v65_desktop_window.py`、`tests/test_ui_copy_style.py`。保持 `story_star` 的路由、状态机、旧图、回归用例和 `PC_ONLY_ROUTES` 身份可追溯。

- [ ] 先写测试。照 `test_expired_event_tile_is_greyed_and_unselectable` 加一个补星用例。断言 `window._route_checks["story_star"]` 可见于任务列表且不可勾选，灰态提示含「暂不可用」或「暂缓」，普通主线仍可勾选。按 `test_expired_event_is_dropped_from_old_sessions_and_plans` 的写法，验证旧会话携带 `story_star` 和 `arena` 时只运行 `arena`。活动结束的原用例继续通过。
- [ ] `PAUSED_ROUTES` 已包含 `story_star`，`RouteInfo.selectable` 当前仍只看 `expired`。复用名单，在 `RouteInfo.selectable` 使用 `return not self.expired and self.mode not in PAUSED_ROUTES`。通过现有 Qt 灰态路径禁用勾选及任务设置。给补星卡显示「暂缓」，保留已结束活动原有提示。控制器旧会话清理、分组选择和 `resolve_plan()` 使用现有 `selectable`；运行通知要区分暂缓任务和已结束活动。所有项目都不可执行时继续报明确的空计划错误。
- [ ] 验证两种后端都显示灰态，旧会话和分组全选不会启动补星。PC 普通主线仍能排入计划。若工作区已完成任一条，保留实现并补对应证据。

```powershell
Invoke-OfflinePytest @(
    'auto_game_unified/tests/test_desktop_controller.py',
    'auto_game_unified/tests/test_v65_desktop_window.py',
    'auto_game_unified/tests/test_ui_copy_style.py',
    'auto_game_unified/tests/test_desktop_preflight.py'
)
```

## 4. 任务 1　盘点模拟器用例和接通第一条全流程回放

**执行者可改**　新增 `tests/test_shared_pc_scenarios.py`，必要时只在当前路线的测试文件里复用已有回放函数。保留 `tests/test_shared_pc_routes.py` 的装配测试。第一条选已具备正反例的成就领取。第一条通过后再照同样的写法铺开各组，避免先搭一套新框架。

- [ ] 以 `games/epic7/modes.py::MODE_SPECS`、`games/epic7/daily_tasks.py::DAILY_TASKS`、`desktop/catalog.py` 为准。给每条路线记录默认入口、默认选项、已有模拟器 pytest 节点、关键反例、合法终点与已知缺口。输出按第 9 节格式回报。用 `pytest --collect-only -q` 核对节点名，单张截图只能记为其实际验证的步骤。
- [ ] 第一条回放只替换窗口边界。用 `core.runtime.Runtime(capture=fixture_capture, click=record_click, back=record_back, dry_run=False, monotonic=fake_clock)`，禁用真实输入。用 `monkeypatch` 替换 `main._build_runtime`，调用 `main.run_mode(spec=get_mode("achievement"), dry_run=False, max_cycles=1, start_state=spec.default_state, window_backend=backend)`。保留真实导航、弹窗守卫、状态机、Runner 和收尾，结束后检查本次产生的动作记录。`dry_run=False` 只在这个完全隔离的测试进程内使用，使正常生产分支真正执行。
- [ ] 先查 `SharedAchievementTests.test_shared_pc_normal_entry_recognises_lobby_menu_and_achievement` 的导航分段，以及 `tests/fixtures/epic7_achievement/` 已有的 `page_sim_live_20261109.png` 和 `reward_popup_sim_live_20261109.png`。回放从稳定大厅开始，按已验证的动作推进到进成就、领取、奖励回执和回大厅。每个需要稳定确认的页面提供足够的可读帧。若全部现有样本只覆盖分段，先做分段回放，登记缺少的那一步，勿拼接互相矛盾的账号状态或伪造回执。
- [ ] 保留模拟器原始用例，迁移用例至少对 `emulator` 和 `pc` 两个入口运行同一组已知期望。测试版窗口在意外点击、滑动、返回或没有读数时应失败并给出当前页信息。复用现有假时钟模式 `tests/test_epic7_side_story_countdown.py::_ReplayRuntime` 和 `_replay`。终止条件和业务数都要有断言。
- [ ] 用 `tests/test_shared_pc_routes.py::assembly` 的方式清空 `_TEMPLATE_CACHE`，记录本次 `cv2.imread` 的运行模板路径。在 PC 案例断言 `templates/**/pc/**` 的读取次数为零。可以先对一个已验正例加入轻度模糊或亮度变化，正例仍能行动、近似反例仍拒绝才留用。图片变体保留原画布与位置，在内存生成。无需给所有帧穷举参数。

首批场景断言采用以下结构，具体动作名和回执直接引用既有测试，不在回放里伪造结果：

```python
spec = get_mode("achievement")
monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)
result = main.run_mode(
    spec=spec,
    dry_run=False,
    max_cycles=1,
    start_state=spec.default_state,
    window_backend=backend,
)
assert actions.count("claim-all") == 1
assert result.completed_cycles == 1
assert result.note == "领取成就奖励 1 次"
assert result.closeout_warning is None
assert any("收尾=已回到首页" in line for line in logs)
```

给动作记录可沿用现有 FakeRuntime 的 `click(point, action=...)` 约定。用真实 `Runtime` 时可从 `emit` 收集带动作名的日志，底层输入回调单独记录坐标并断言落在原用例的控件内。重复输入和业务完成量要分别核对。

## 5. 任务 2　优先补齐大厅导航和奖励弹窗

### 2A　大厅三个共用入口

**执行者可改**　`tests/test_navigation.py`；有正反例支撑时，可在 `games/epic7/navigation.py::Epic7Navigator._locate` 的现有候选逻辑内补有限范围的识别。复用 `shared_text.find_exact_text` 或 `confirm_text_template`，保留现有匹配优先级和转场确认。玩家入口确有页面结构变化时，交回失败帧与候选落点供验收者确认。

| 实机失败锚点 | 受影响流程 | 回放验收 |
| --- | --- | --- |
| `lobby_side_story` | 支线故事、月光剧场、只读倒计时 | 稳定大厅识别当前可用卡片，转到已确认的支线页。快捷菜单、前景弹窗、同名文本和入口缺失时不点。 |
| `lobby_battle` | 迷宫强化石、月塔 | 识别当前大厅「战斗」入口并验收实际战斗菜单。拒绝退出确认、其他绿色按钮和只出现章节标题的帧。 |
| `lobby_sanctuary` | 圣域收菜 | 在现有左栏区域和当前页确认后点击。拒绝暗头像、折叠菜单、遮挡、其他页上的同名文本。 |

- [ ] 以 `test_lobby_entries_fall_back_to_their_text_labels_on_a_new_backdrop`、`test_lobby_side_story_falls_back_to_white_text_on_new_art` 为基础。可用的现有素材有 `tests/fixtures/epic7_navigation/lobby.png`、`lobby_no_newstory_badge_live_20261122.png`、`lobby_menu_items_missing_20261121.png`、`quick_menu_over_lobby.png`。用同一识别入口在两端验证落点和邻近误点。
- [ ] 对位置改变、卡片消失、只有 OCR 字样但找不到可用控件的帧返回未知。不得因 15:23 日志出现「缺少锚点」，直接断言按钮不存在或把 ROI 扩整屏。复现不出来就保留原日志位置和最接近的可复现反例，交下一轮核对。

### 2B　「获得奖励」共用外观和各路线回执

**执行者可改**　`tests/test_epic7_story_pc.py`、`tests/test_knights_donation.py`、`tests/test_global_popups.py`。生产代码由验收者完成或在明确建议和回放证据齐备后核准。可复用的入口是 `global_popups.find_reward_notice_close()`、主线 `StoryStateMachine._locate` 的 `bonus_reward`、捐赠 `_at_reward_popup`。

- [ ] 用 `tests/fixtures/epic7_story/bonus_reward.png`、`tests/fixtures/epic7_knights_donation/reward_popup.png` 做可重复的离线测试。工作区仍有最新诊断时，另用 `runtime_diagnostics/epic7_story/20261129_152319_546477_timeout_wait_complete.png` 和 `runtime_diagnostics/epic7_knights_donation/20261129_151534_045788_timeout_resource_support.png` 核对真实缺口。这两张图片无需入库，正式用例也不能依赖它们一定存在。
- [ ] 测试同时检查标题、当前关闭控件和前景归属。主线看到发放回执后只关闭一次，等已登记的下一页再记账。捐赠仅把**本轮待确认支援**与「成功支援」回执对应一次，再回资源列表。回执不明时保留已提交记录，禁止重发支援。
- [ ] 成就奖励、登录奖励、每周奖励、页面灰化和没有关闭字样各保留反例。可以共享识别「标题与关闭控件」，由各路线保留自己的业务回执和关闭时机。全局守卫不能提前消费捐赠、主线等需要路线计数的回执。

### 2C　支线倒计时入口和只读边界

**执行者可改**　`tests/test_epic7_side_story_countdown.py`。优先接任务 2A 的大厅修复。倒计时主流程用现有总览、支线列表、详情和分钟读数夹具回放。使用共享 resolver，已有显式历史 `TemplateDir` 案例继续只作为历史对比。

- [ ] 「期次主页」和「观看故事」是现有 PC 现场采到的页面，旧注释中的「PC 专属」记录了当时的取图策略。为这两个页面补用例时，让两端都按相同的页面语义判定。先复用可确认的转场契约，未知落点按现有只读边界停止。保持仓库已有素材不变。
- [ ] 用 `sub_story_list_live_20261112.png`、`episode_countdown_live_20261112.png`、`episode_countdown_minutes_live_20261129.png` 和结束态帧。核对进入普通支线、读小时或分钟、结束态提示、回大厅。读不到时保留旧读数与原时间。页面已换时不得重复点旧位置。
- [ ] 「观看故事」章节页是负例，禁止点观看、冒险或战斗。加入「战斗开始确认在前景」的巡检入口负例，复用 `tests/test_global_popups.py` 中现成的战斗确认帧。若全局守卫点击「不再显示」从而提交开战，录下动作和测试节点交验收者修复。禁止设置一个伪造的正常结果绕过这个用例。

## 6. 任务 3　批量迁移剩余路线的默认场景

以左列做分工，各 Agent 只改自己的对应测试。代码确实存在共享缺口时，交回首个失败事实、正反例和建议落点。公共文件安排单独一批，不由多个人同时改。表内列的是起点，任务 1 的盘点决定每条路线的全部覆盖范围。

| 路线 | 先用这些测试 | 默认闭环与关键分支 |
| --- | --- | --- |
| 竞技场、世界首领战 | `test_arena_runner.py`、`test_arena_evidence.py`、`test_arena_purchase_popup.py`、`test_world_boss_runner.py`、`test_world_boss_evidence.py` | 入场、对战、胜负结算、计数和回大厅。分别覆盖旗帜不足和首领次数耗尽。购旗价格和回执交验收者。 |
| 成就、圣域 | `test_achievement.py`、`test_sanctuary.py` | 领奖或可观察的空态、遮挡、分类或区域切换及回大厅。重复领奖不可计两次。 |
| 主线、狗粮、远征 | `test_story_runner.py`、`test_main_story.py`、`test_epic7_fodder.py`、`test_fodder_runner.py`、`test_epic7_expedition.py`、`test_expedition_runner.py` | 开战前后、结算、禁用或无资源、正确计数与合法结束页。自动战斗、出战与资源开关按原合同。 |
| 支线、月光、月塔、迷宫、活动剧情 | `test_epic7_side_story.py`、`test_epic7_side_story_countdown.py`、`test_moonlight_theater.py`、`test_epic7_tower.py`、`test_labyrinth_stone.py`、`test_epic7_activity_story.py` | 按既定入口和终点走一个默认流程，覆盖已有自然结束与危险误认反例。门票、传送、购买和确认边界按既有设置。 |
| 捐赠、刷书签、英雄合成 | `test_knights_donation.py`、`test_shop_refresh_runner.py`、`test_shop_refresh_evidence.py`、`test_hero_synthesis.py`、`test_hero_evidence.py` | 捐赠核对入账一次。刷书签核对商品、报价、扣款和真实回执，保持消费门槛。合成缺列表 SSS 保护时仍阻断，红点、传送及材料选择由验收者复核。 |
| 宠物、企鹅、装备制作 | `test_pet_adoption.py`、`test_penguin_purchase.py`、`test_epic7_craft_equipment.py` | 宠物免费领养；企鹅、装备按现有默认数量、资源开关和业务回执验证。无额度和前景遮挡要能停。 |

- [ ] 每条先交默认和强相关反例。保留设置项并记录已验证、待补的具体组合。普通开关、默认值、支付预算、无资源语义、回执数和终点继续采用原合同。
- [ ] 高风险判据先由执行者补现有素材回放，验收者负责生产补丁或逐条审定。包括旗帜两种付款资源、书签报价与单次扣款、英雄 SSS 保护、自动确认开战、迷宫传送或购买。安全门拦截可以作为防护分支通过的证据，不能当作相应真实业务已闭环。
- [ ] 合并前跑一个离线每日任务组合。使用现有 `tests/test_daily_tasks.py`，核对前一条回到大厅后下一条才启动，失败能保留已完成量，段间复用共享模板，倒计时只读巡检能正确汇报。补星、社区签到和过期活动的筛选不能阻断可运行任务。

## 7. 执行命令和检查顺序

每个 Agent 在 PowerShell 终端保存以下函数后，按所领任务选择测试。Qt 回归使用仓库现有的测试启动方式。

```powershell
Set-Location -LiteralPath 'D:/AI/codex/auto_game'
$migrationPython = '.\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $migrationPython)) { throw '未找到仓库父目录的 .venv Python' }
function Invoke-OfflinePytest {
    param([string[]]$CasePaths)
    $testRunRoot = Join-Path (Get-Location).Path 'auto_game_unified/runtime_logs'
    $testRunDir = Join-Path $testRunRoot ('_pytest_pc_migration_' + [Guid]::NewGuid().ToString('N'))
    & $migrationPython -B -m pytest -q --basetemp $testRunDir @CasePaths
    Write-Output "pytest exit code = $LASTEXITCODE"
}
git -C auto_game_unified status --short
Invoke-OfflinePytest @('auto_game_unified/tests/test_shared_pc_routes.py')
```

改导航、奖励或倒计时后先跑同组定向测试，用失败节点反复验证即可：

```powershell
& $migrationPython -B -m auto_game_unified.tools.check --plan --files games/epic7/navigation.py games/epic7/story.py games/epic7/knights_donation.py
Invoke-OfflinePytest @(
    'auto_game_unified/tests/test_navigation.py',
    'auto_game_unified/tests/test_epic7_story_pc.py',
    'auto_game_unified/tests/test_knights_donation.py',
    'auto_game_unified/tests/test_epic7_side_story_countdown.py',
    'auto_game_unified/tests/test_global_popups.py',
    'auto_game_unified/tests/test_global_popups_pc.py',
    'auto_game_unified/tests/test_daily_tasks.py'
)
git -C auto_game_unified diff --check
```

提交前按仓库规定用钩子做最后检查。一般执行 Agent 交目标文件和定向结果即可，验收者在合并结果上统一做编译、静态检查和全量离线回归，保留日志及实际退出码。已有红灯在报告标清来源，禁止把测试改成宽松断言来消红。

```powershell
& $migrationPython -B -m compileall -q auto_game_unified
& $migrationPython -B -m ruff check auto_game_unified
Invoke-OfflinePytest @('auto_game_unified/tests')
```

## 8. Codex 验收清单

1. 对照任务的文件边界和工作区基线审查 diff，核对默认配置、资源上限、暂停名单、动作归属和计数。确保运行模板没有新增、复制或重新启用 PC 覆盖。
2. 复跑关键旧用例与新回放，抽查 PC 入口确实走 production resolver 和真实 Runner。只在窗口边界使用测试替身，业务回执来自输入帧和原状态机。
3. 核对成功和停机证据。默认主路径至少有其原合同规定的起点、实际动作、目标确认、业务结果和合法终点。确认延迟或未知时仍不重复触发扣费、开战、合成等不可逆动作。
4. 核对每条默认流程与可选设置的记录，既有默认路径通过即可接受该路线阶段成果。缺 PC 玩法、暂停路线、已知变体和维护项各自写清原因。开源维护可以持续补充用例和识别规则。
5. 按仓库规则复跑模拟器回归、正常入口、零覆盖装配、PC 场景回放和相关安全反例。共享逻辑变动在整合后统一跑全量。最后逐条给出通过、需返工或等待既有证据的结论。

## 9. 执行 Agent 回报模板

每批回报一张表，后接改动文件及验证输出。下面的第一行只是基线样例，实际回报填本次证据：

| 路线及子场景 | 原模拟器用例 | PC 回放节点 | 结果与业务回执 | 未覆盖设置或阻塞 |
| --- | --- | --- | --- | --- |
| 成就默认领取 | `tests/fixtures/epic7_achievement/reward_popup_sim_live_20261109.png` 是可引用的模拟器奖励正例，另列实际用例节点 | 回报时填写收集到的 pytest 节点 | 回报实际次数、收尾与零覆盖证据 | 写明具体设置或无 |

- 任务编号，实际修改的文件和每个文件的一句话说明。
- 复现前的失败节点，修改后的命令、退出码、通过及失败数。对缺少复现证据的项，给出现有素材位置和第一个缺失的业务步骤。
- 仍需验收者决定的事项，写出候选点、拒绝条件或业务差异。涉资源分支给出期望回执和禁止重复动作的断言。
- 确认执行过程是离线回放，并报告本次是否增加运行素材或读取覆盖图。

**可直接发给执行 Agent 的起始指令**

> 阅读本交接单和仓库 `AGENTS.md`。只领取我指定的任务编号。在当前工作区用已有模拟器素材和用例完成离线回放，先复现再改，保持 PC 覆盖图关闭。按页面和业务状态共用识别与转场。只在一端采到的样本按共享流程处理，确需平台分支时交同条件对照证据。默认业务能完整走通可交阶段验收，未齐设置列出具体条件。主线补星留卡片置灰，社区签到排除于 PC。完成后按第 9 节回报文件、脚本命令和真实测试结果，由验收 Agent 独立检查。

## 10. 第一批安全修复结果（2026-11-30）

三项都以仓库已有夹具先复现红灯，再做最小修改。未打开游戏、未新增或复制运行图片。PC 正常入口仍由
`resolve_template_dir(..., "pc")` 装配（`shared_only=True`，读到 `pc/` 覆盖图会直接抛
`FileNotFoundError`），所以本轮 PC 用例的覆盖图读数为零是结构性保证，不依赖断言。

### 10.1 英雄合成：满刻印不再判成可当材料

| 项 | 内容 |
| --- | --- |
| 复现节点 | `tests/test_shared_pc_scenarios.py::test_pc_max_imprint_page_stays_unknown_and_never_acts` |
| 修复前 | 退出码 1：`assert <SafetyClass.NON_SSS: 'non_sss'> is <SafetyClass.UNKNOWN>` |
| 根因 | `hero_vision._classify_current_hero` 的「按钮饱和度 ⇒ 普通英雄」兜底没有页面前提。满刻印页**没有刻印按钮**，按钮区被底部橙色提示条占住（`imprint_button_saturation` 读到 157），共享评级图在这一帧只有 0.19 ⇒ 返回 NON_SSS，等于把这个英雄标记为「可以拿去当材料」。 |
| 修改 | `games/epic7/hero_vision.py`：分类先要求「这是英雄列表页」（`_hero_info_tab_selected`，列表页独有证据），不是列表页一律 `UNKNOWN`。`modes._build_hero_synthesis` 保持原样（共用素材入口继续走模拟器判据）。 |
| 正向对照 | `test_pc_hero_list_still_reads_an_ordinary_hero_as_non_sss`：同一套共享判据在 PC 英雄列表上仍放行普通英雄，保护没有退化成一律阻断。 |
| 回归 | `test_shared_pc_scenarios.py`、`test_hero_synthesis.py`、`test_hero_synthesis_pc_reddot.py`、`test_hero_synthesis_pc_notice.py`、`test_hero_layering.py`、`test_hero_evidence.py` 共 267 passed，退出码 0。 |

残留缺口：满刻印**页内逃生**（底部提示条）原判据是 PC 专属图，共用素材口径下不加载。该页现在停在
`UNKNOWN` 并阻塞动作（符合本轮「共享保护未通过前保持阻断」的要求），换下一个英雄的逃生路径留待后续。

### 10.2 开战确认：只在「已承诺开战」窗口内处理

| 项 | 内容 |
| --- | --- |
| 复现/反例 | `tests/test_global_popups.py::test_global_guard_never_starts_a_battle_outside_the_committed_window`（`emulator` 与 `pc` 各一条）：确认帧当首帧时守卫零点击、零日志。 |
| 合法正例 | `test_global_guard_dismisses_battle_start_confirm`：窗口打开时恰好点一次「不再显示」。 |
| 迟到反例 | `test_late_battle_start_confirm_is_not_submitted_again`：战斗结束（窗口关闭）后同一帧再出现，不补点。 |
| 窗口时机 | `test_the_battle_window_is_open_only_during_the_handoff`：移交段为真、前后为假。 |
| 修改 | `core/runtime.py` 新增 `battle_entry_committed` 与 `note_battle_entry_committed()`；`games/epic7/global_popups.py` 的 `_find_popup` 只在该窗口内认这颗弹窗；`games/epic7/runner_base.py` 新增 `_commit_battle()` 并替换三处移交调用；`games/epic7/transactional_runner_base.py` 在移交段内开关同一窗口；`games/epic7/global_popups_pc.py` 的包装层原样透传关键字参数（漏传会 `TypeError`）。 |
| 回归 | `test_global_popups.py` + `test_global_popups_pc.py` 158 passed；`test_story_runner.py`、`test_fodder_runner.py`、`test_arena_runner.py`、`test_expedition_runner.py`、`test_world_boss_runner.py`、`test_moonlight_theater.py`、`test_story_star.py`、`test_daily_tasks.py` 共 384 passed，退出码均为 0。 |

### 10.3 骑士团捐赠：每笔支援只提交一次

| 项 | 内容 |
| --- | --- |
| 复现节点 | `tests/test_knights_donation.py::KnightsDonationRunnerTests::test_the_support_confirm_is_submitted_once_by_the_real_runner`（确认帧按住 16 个轮询周期，超过 8 秒重试窗口） |
| 修复前 | 同一份回放录得 `confirm-support` 两次（`['support-one', 'confirm-support', 'confirm-support', 'dismiss-reward']`），断言 `1 != 2`。 |
| 根因 | 两处叠加：状态机每帧都返回 `confirm-support`；主循环在「来源页还在」时把上一个动作重发一遍（转场重试）。只改状态机仍会重复一次。 |
| 修改 | `games/epic7/knights_donation.py`：确认提交后记 `support_submitted`，确认框还在时只等不发；回执才 `supported_count += 1`（`support_receipt_pending` 跨页保留，迟到回执只入账一次）；预览快照同步这三个字段。`games/epic7/route_action.py` 新增契约字段 `irreversible`，`runner_base` 的转场重发分支对不可逆动作不再补点。 |
| 三个断言 | 连续同帧：`test_a_still_visible_confirm_dialog_is_submitted_only_once`；迟到回执：`test_a_late_receipt_books_once_without_resubmitting`；成功入账：`test_a_confirmed_support_is_booked_only_by_the_reward`。 |
| 回归 | `test_knights_donation.py`、`test_knights_donation_pc.py`、`test_transition_contracts.py`、`test_conclusion_gate.py`、`test_manual_stop_propagation.py` 124 passed；`test_route_actions.py`、`test_route_contract.py`、`test_route_contract_wiring.py` 27 passed，退出码均为 0。 |

### 10.4 检查命令

```powershell
Set-Location -LiteralPath 'D:/AI/codex/auto_game'
$py = '.\.venv\Scripts\python.exe'
$run = Join-Path (Get-Location).Path ('auto_game_unified/runtime_logs/_pytest_b1_' + [Guid]::NewGuid().ToString('N'))
& $py -B -m pytest -q --basetemp $run 'auto_game_unified/tests/test_shared_pc_scenarios.py'
& $py -B -m compileall -q auto_game_unified
& $py -B -m ruff check auto_game_unified
```

`compileall` 退出码 0；`ruff` 退出码 0（All checks passed）。

全量离线回归（`auto_game_unified/tests`，新 `--basetemp`）退出码 1：**3740 passed、1347 subtests passed、1 skipped、1 failed**。唯一红灯是基线已有的
`tests/test_packaging_self_check.py::test_report_lands_in_the_requested_data_directory`：自检按 PC 口径加载「主线补星」模板，而
`games/epic7/templates/story_star/` 下只有 `pc/` 一套图（补星是任务 0 暂停的路线），共享口径找不到 `episode_title.png`。
同一红灯出现在 2026-11-29 23:06 的基线全量（`runtime_logs/pc_acceptance_full_20261129-230641.xml`，`failures="1"`、同一条用例），本轮未改模板与自检代码。
候选修法（留待验收者定）：自检跳过 `PAUSED_ROUTES`，或把暂停路线的共享图缺失记成「跳过」而不是失败。

### 10.5 第二批待办（未开始）

按 §4～§6 推进：成就全流程回放到「奖励已关闭 + 完成量 1 + 回大厅」、大厅三入口的实际动作与目标页、
支线倒计时共享 resolver、逐路线默认场景盘点表、真实编排的离线每日任务组合。工作区留有前一晚未验的
四份用例（`test_navigation.py`、`test_epic7_story_pc.py`、`test_epic7_side_story_countdown.py`、
`test_global_popups_pc.py`），本轮复跑 190 passed，可作第二批起点。

## 11. 第一批返工（2026-11-30 · 复验后）

复验给出的两条分支都已补齐；英雄合成与自检按复验结论保留/补正。改动仍全部离线，未新增图片。

### 11.1 开战确认：授权绑在开战动作上，确认只提交一次

| 复验问题 | 修法 | 证据节点 |
| --- | --- | --- |
| 确认框一直可见时守卫连点 4 次「不再显示」 | `Epic7GlobalPopupGuard.__call__` 对该弹窗的点击预算改为 **1**（其余弹窗仍是 4）；点完只等画面推进，等不到按 `failure_seconds` 失败关闭，绝不补点 | `test_the_battle_confirm_is_submitted_only_once_while_it_stays_visible` |
| 远征点了开战后确认框先出现，授权要等识别成「战斗中」才开 ⇒ 一直等到超时 | 新增契约位 `RouteAction.starts_battle`。远征（普通/快速）与月塔的 `battle-start` 声明它；`TransactionalRunnerBase` 在**点击之前**打开窗口，转场（含守卫点掉确认）与随后的移交走完再关 | `test_the_battle_window_opens_before_the_transition_is_awaited`、`test_only_the_start_click_counts_as_a_battle_commitment` |

为什么不用「目标状态里有战斗中」推断：去队伍页那种中途站的落点也含「战斗中」（队伍已保存时点了直接开打），
授权错对象会让**残留**确认被点掉。字段与理由写进 `docs/TRANSITION_CONTRACTS.md`「动作的判据」第 4、5 条。

### 11.2 骑士团捐赠：直接支援也入账，同一行不重复提交

| 复验问题 | 修法 | 证据节点 |
| --- | --- | --- |
| 有的行点「支援」直接发奖，回执到了却记 0 笔 | `support-one` 提交时就置 `support_receipt_pending`（二次确认路径不变）；`_at_reward_popup` 只按它入账一次 | `test_a_direct_support_is_booked_by_its_reward` |
| 回执未出现、列表不变时两端重复点同一行 | ① 新增 `submitted_rows`（按按钮 y 记，**下滑不清**、回执才清）并参与挑行；② `support-one` 标记 `irreversible`，主循环不再把上一动作重发回同一格；③ 不可逆动作**只禁重发**，不吞状态机刚算出的新决策（否则换页/收工的动作会被永远压住） | `test_an_unreceipted_support_never_clicks_the_same_row_twice`、`test_the_real_runner_never_submits_the_same_row_twice` |

有意改写的用例：`test_the_four_futile_clicks_end_the_support_section_in_place` 原先守「连点同一格 4 次后掉头」——
那 4 次里第 2~4 下正是主循环把上一动作重发回同一格（就是复验说的重复提交）。现改为
`test_a_futile_support_row_is_clicked_once_then_the_section_turns_to_weekly`（每格一次 → 下滑 → 每周任务），
`support_closed` 自救合同另由 `test_exhausted_support_action_ends_the_section_in_place` 直接守住，覆盖面没有减少。

### 11.3 打包自检跳过暂停路线

`packaging/entry.py` 的路线模板检查跳过 `PAUSED_ROUTES`，报告写「N 项全部可加载（跳过 X 条已暂停路线）」。
`tests/test_packaging_self_check.py` 两条用例转绿；补星（`story_star`）只有 `pc/` 素材不再把自检钉红，
可运行路线的检查一条没少。

### 11.4 本轮验证

| 范围 | 结果 | 退出码 |
| --- | --- | --- |
| 捐赠（含新增/改写 5 条） | 73 passed | 0 |
| 弹窗两端 + 兜底 + 打包自检 | 291 passed | 0 |
| 开战窗口、动作契约、远征、月塔 | 137 passed | 0 |
| 全量离线（新 `--basetemp`） | **3746 passed、1 skipped、1347 subtests、0 failed** | 0 |
| 编译 / ruff | 通过 | 0 / 0 |

全量比基线多 6 项通过：新增用例 + 原先失败的自检用例转绿。工作区同时存在另一路（Codex）的未暂存改动
（`unknown_popup_allowed`、月光剧场未知弹窗闸门等），两边改动共存且全量通过，本轮未改动对方的文件内容。

## 12. 第二批返工前的安全阻塞（2026-11-30 · 复验后）

### 12.1 开战确认：提交记录跨抓帧、跟随本次开战

复验反例：同一次授权里「确认框 → 普通帧 → 确认框」两端都点两次。原因是点击预算是
`__call__` 的局部变量，每次抓帧都从 0 重新计数。

修法：`Epic7GlobalPopupGuard` 实例上记 `_battle_confirm_submitted` / `_battle_confirm_submitted_at`，
提交一次后只等画面推进；**窗口由关到开**（False→True，即下一局开战）才清零。窗口内的普通抓帧不清。
等过 `failure_seconds` 仍不推进就按「不重复提交」安全停止并留诊断。

证据：`test_battle_confirm_submission_survives_a_plain_frame`（`emulator` / `pc` 两端）+ 原有
单次提交正例与迟到反例。

### 12.2 骑士团捐赠：回执未明时完全停手

复验反例：把同一成员行在现有夹具中下移 45px，两端再次选中并重复提交 —— 记录 y 坐标挡不住重排。

修法：**回执未明 ⇒ 不下滑、不新支援**。
`_at_resource_support` 顶部在 `support_receipt_pending` 且 `pending_support_y` 已结算时直接 `return None`；
第 0 步结算「已提交但没等到奖励」的那一行后也直接 `return None`（待回执标记不清，迟到回执仍只入账一次）。
等不到回执由状态超时失败关闭、保留待确认状态和诊断。

有意改写的旧用例（原断言与新的安全口径冲突）：
- `test_a_row_that_shows_no_reward_is_skipped_and_the_next_button_is_tried`
  → `test_a_row_without_a_receipt_waits_instead_of_trying_the_next_button`；
- `test_when_every_visible_row_is_unreachable_it_scrolls_instead_of_repeating`
  → `test_an_unknown_receipt_never_scrolls_to_another_row`；
- 「连点同一格 4 次后掉头」→ `test_no_receipt_stops_with_one_submission_and_keeps_the_pending_state`
  （一次提交、安全超时、待确认状态保留）。`support_closed` 自救合同仍有独立单测。

新增 45px 反例：`test_a_member_row_moved_by_45_pixels_is_not_submitted_again`（现有夹具的内存变体）。

### 12.3 并行改动：未知弹窗兜底吞掉主线奖励（仅复现，未改）

用现有夹具只读复现：`tests/fixtures/epic7_story/bonus_reward.png` 在
`allow_unknown_popup=True` 时被 `_find_popup` 判成 `unknown_popup`（0.8982），`False` 时返回 `None`。
这条兜底会在主线状态机读回执之前先关掉弹窗；月光剧场的开关只保护月光。
**建议由并行作者单独验收**：把兜底改成按路线声明开启（默认关闭），或至少在必须保留业务回执的路线
（`reward_notice_guard=False` 一类）里跳过。本轮未改动对方代码。

### 12.4 验证

- `test_global_popups.py`、`test_global_popups_pc.py`、`test_knights_donation.py`、
  `test_knights_donation_pc.py`、`test_battle_safety_invariants.py`、`test_moonlight_theater.py`：
  **358 passed**，退出码 0。
- 全量离线（`auto_game_unified/tests`，新 `--basetemp`）：**3749 passed、1 skipped、
  1347 subtests passed、0 failed**，退出码 0。
- `compileall` 退出码 0；`ruff` 退出码 0（All checks passed）。

## 13. 第三轮返工（2026-11-30 · 复验后）

### 13.1 开战确认：提交记录重置挂在开窗沿

复验反例：关闭第一局授权、再打开第二局授权，中间没有抓帧 ⇒ 守卫仍当第一局已提交，第二局超时。
守卫看不到「授权关闭」那一帧，就不能靠它推断新的一局。

修法：提交记录（`battle_confirm_submitted` / `_at`）搬进 `Runtime`，
`note_battle_entry_committed(True)` 在 **False→True 开窗沿**清零；守卫只读写这份记录。
证据：`test_next_battle_reopens_the_confirm_submission`（`emulator` / `pc` 两端），
同一次开战的跨抓帧反例与单次提交正例继续保留。

### 13.2 捐赠：先处理待确认，再决定是否切页

复验反例：支援已提交 → 回执未到 → 页面显示 `200/200` → 两端切到每周任务并点领奖，
下一笔奖励混入这笔支援的回执判断。原因是「支援这一节收工 / 上限满」的分支排在回执判定前面。

修法：把回执未明的两道判定移到 `support_limit_full` 与 `support_closed` **之前** ——
回执未到就只等待，不切页、不领奖、不下滑、不新支援。
证据：`test_a_full_limit_waits_for_the_pending_receipt_before_switching`。

### 13.3 未知弹窗兜底改为按路线声明开启

复验：两端正常入口装配守卫，主线奖励帧仍被判成 `unknown_popup`（0.8982）。
通用「点击关闭」那行灰字不排他，不能默认参与每帧匹配。

修法：`Runtime.unknown_popup_allowed` 与 `_find_popup` 的缺省值都改为 **False**；
需要兜底的路线显式调用 `note_unknown_popup_allowed(True)`（月光剧场在门票窗口内关闭它，语义不变）。
兜底自身的单测显式开启，另加 `test_route_owned_reward_is_not_consumed_by_the_generic_fallback`
（`emulator` / `pc`）断言主线奖励留给主线读取。
这是并行改动所属范围的行为修正，未改其判据与点击预算。

### 13.4 本轮验证

- `test_global_popups.py` + `test_knights_donation.py`：217 passed；
  跨模块（PC 弹窗、开战窗口、月光、远征、月塔、动作契约、打包自检、每日任务）：352 passed；
  两轮退出码均为 0。
- 全量离线（`auto_game_unified/tests`，新 `--basetemp`）：**3768 passed、1 skipped、
  1347 subtests passed、0 failed**，退出码 0。
- `compileall` 退出码 0；`ruff` 退出码 0（All checks passed）。

未知弹窗兜底现在默认关闭、需按路线显式开启；当前没有路线开启它，月光剧场的门票窗口开关保留。
是否给具体路线重新开启，属于单独验收后的决定。

## 14. 第四轮返工（2026-11-30 · 复验后）：接管已有战斗不创建授权

复验反例：远征与狗粮的真实 Runner 从「战斗中」开始回放，再喂入已有的开战确认帧，
两端都点了「不再显示」—— 这一局不是本轮点开的，此前没有发出任何开战点击。

修法：把「监督这一局」与「给开战确认授权」拆开。
- `ModeRunnerBase._commit_battle(..., authorize_battle_confirm=False)`：入口一（无动作、
  停在战斗态，即开局接力）只监督；入口二/三（本轮真的发出开战动作）仍给授权。
- `TransactionalRunnerBase._run_committed_battle(..., authorize_battle_confirm=False)`：
  停在局内的分支与竞技场的 `_resume_into_committed_battle` 只监督；点击开战后的移交仍给授权。

双端回归：`test_taking_over_a_running_battle_never_confirms_a_leftover_dialog`
（`emulator` / `pc` × `expedition` / `fodder` 四组）断言监督照常发生、确认点击为零。
正常开战（`test_global_guard_dismisses_battle_start_confirm`）与连续两局
（`test_next_battle_reopens_the_confirm_submission`）两条正例继续保留。

验证（全量结果见最终回报）：`test_battle_safety_invariants.py` 22 passed；
战斗路线 + 弹窗 + 捐赠 + 每日任务 540 passed，退出码均为 0。
全量离线（`auto_game_unified/tests`，新 `--basetemp`）：**3780 passed、1 skipped、
1347 subtests passed、0 failed**，退出码 0。`compileall` 与 `ruff` 退出码均为 0。

第一批至此已按复验意见逐条补齐；第二批（成就全流程、大厅三入口、支线倒计时、逐路线默认场景、
离线每日组合）尚未开始。

## 15. 第五轮返工（2026-11-30 · 复验后）：授权开在真正输入处

复验反例：狗粮从队伍页认出 `start_battle` 候选后交给战斗监督，监督器还没点「开始战斗」，
守卫就已经拿到授权；残留确认帧的两端第一次点击都是「不再显示」。

修法：授权窗口从「移交时」挪到「真正发送开战输入时」。
- `BattleConfig.allowed_action_starts_battle`（默认 False）：狗粮的监督器配置打开它。
- `BattleSupervisor.run` 在 `runtime.click(action_point, action_name)` **之前**开窗，
  随后由 Runner 的移交 `finally` 收口（无论哪条入口都收口，避免监督器开的窗漏关）。
- `ModeRunnerBase` 入口二（开战输入由监督器代点）改为 `authorize_battle_confirm=False`。

回归：
- 反例 `test_supervisor_handoff_without_the_start_click_has_no_authorization`（`emulator` / `pc`）：
  真 Runner + 假监督器（不点击）→ 零确认点击、监督照常发生。
- 正例 `test_battle_start_input_opens_the_authorization_at_click_time`：
  真 `BattleSupervisor` 点「开始战斗」那一帧，授权已打开。
- 接力、正常开战、连续两局三套旧用例继续保留。

验证：`test_battle_safety_invariants.py` + `test_battle_supervisor.py` 等定向 478 passed；
全量离线（`auto_game_unified/tests`，新 `--basetemp`）：**3783 passed、1 skipped、
1347 subtests passed、0 failed**，退出码 0。`compileall` 与 `ruff` 退出码均为 0。

## 16. 第六轮返工（2026-11-30 · 按交接单一次收清所有开战入口）

承接 `2026-11-30-battle-confirm-handoff.md`。本轮只改授权来源，不改判据、阈值或模板，
不启动游戏、不补图、不恢复 PC 覆盖图。

### 16.1 修复前复现

- `test_supervisor_switch_action_does_not_open_the_battle_window`：狗粮监督器点
  `switch-to-normal-battle` 时 `seen_at_click == [True]`，旧路线级布尔给切换误开授权。
- `test_prepare_battle_landing_in_battle_never_confirms_leftover_dialog[emulator|pc]`：
  远征只点 `prepare-battle` 却直接落入战斗，实际点击序列为
  `prepare-battle → dismiss-battle-start-confirm`，两端都误点确认。

### 16.2 生产修改

- `core/battle_supervisor.py`：`allowed_action_starts_battle: bool` 换成
  `battle_start_action_name: str | None`；只在实际点击名精确相等时开窗。
- `games/epic7/fodder.py` / `games/epic7/story.py`：分别配置 `start_battle` /
  `start_mission`，切换、跳过、战斗指南均不开窗。
- `games/epic7/transactional_runner_base.py`：`_run_committed_battle` 改为纯监督；
  开窗只发生在主循环执行 `RouteAction.starts_battle` 的点击路径，`finally` 收口。
  远征 `prepare-battle` 落到 `TEAM` 或 `BATTLE` 都不授权。
- `games/epic7/runner_base.py`：`_commit_battle` 默认关闭授权；入口三（主线
  `start_mission`、世界首领战 `battle-start`、暂停中的补星 `start-mission`）显式传入
  `authorize_battle_confirm=True`。接管与监督器代点保持关闭。
- `games/epic7/arena.py` / `games/epic7/expedition.py`：快速页切换动作改成
  `switch-to-normal-battle`，`starts_battle=False`；目标含 `TEAM` 与 `BATTLE`，
  转场回执要求 `PreBattleMode.NORMAL` 且普通开战按钮可见，只有下一轮真正的
  `battle-start` 才开窗。竞技场自有 `run` 在真实开战点击处开窗并在 `finally` 关闭。

### 16.3 生产授权写入点清单

| 动作 / 入口 | 开窗点 | 关窗点 |
| --- | --- | --- |
| 监督器代点 `start_battle` / `start_mission` | `core/battle_supervisor.py` 实际点击前，精确动作名匹配 | Runner 移交的 `finally` |
| 主循环 `RouteAction.starts_battle` | `transactional_runner_base.py` `_execute_transition` 前 | 同一段 `finally`，覆盖转场与监督 |
| 竞技场真实 `battle-start` | `arena.py` 自有 `run` 点击前 | 同一段 `finally` |
| 主线 / 世界首领战直接入口 | `runner_base.py` 入口三显式 `authorize_battle_confirm=True` | `_commit_battle` 的 `finally` |
| `switch-to-normal-battle`、`prepare-battle`、接管、跳过、确认、自动开关 | 无写入点 | 无需关闭 |

`Runtime.note_battle_entry_committed` 是唯一状态入口，开窗沿重置确认提交记录；
全局守卫只读该状态，不再持有第二份授权或提交账本。`_run_committed_battle` 不再开窗。

### 16.4 验收矩阵（两端同一批共享夹具）

| 场景 | 结果 | 关键点击顺序 |
| --- | --- | --- |
| 狗粮快速页切换 + 残留确认 | 通过 | 监督器点击记录为 `switch-to-normal-battle` → `start_battle`，开窗状态 `[False, True]`；切换帧零确认点击 |
| 竞技场快速页 → 普通开战 → 确认 | 通过 | `switch-to-normal-battle → battle-start → dismiss-battle-start-confirm`，确认恰好一次 |
| 远征快速页 → 普通开战 → 确认 | 通过 | 同上顺序，确认恰好一次 |
| 远征 `prepare-battle` → 队伍页 → 开战 | 通过 | `prepare-battle → battle-start → dismiss-battle-start-confirm` |
| 远征 `prepare-battle` → 直接进局内 | 通过 | 仅 `prepare-battle`，移交监督零确认点击 |
| 局内接管远征 / 狗粮 / 竞技场 | 通过 | 六种组合均零确认点击，监督照常发生 |
| 正常开战、同局最多一次、下一局重新确认 | 通过 | 现有守卫与本轮动作正例保留，跨抓帧提交记录仍由开窗沿重置 |
| 转场 / 监督超时、点击异常、成就空跑 | 通过 | 窗口关闭后零新增确认点击；未知弹窗仍默认关闭，主线奖励仍归路线 |

### 16.5 验证

修复前反例与修复后正例均使用 `.venv` 与独立 `--basetemp` 离线运行。
定向 12 个文件：`523 passed、230 subtests passed`，退出码 0。
`compileall`、`ruff check`、`git diff --check` 退出码均为 0。
全量离线（`auto_game_unified/tests`，新 `--basetemp`）：
**3794 passed、1 skipped、1348 subtests passed、0 failed**，耗时 18 分 50 秒。
后台任务框架在汇总后把状态标为 failed，但完整输出没有失败项，按 pytest 汇总判定为通过。
交接单完成后的元数据门禁由删除交接单收口，内容已并入本节。

## 17. 第一批独立复验与收尾（2026-11-30）

第 16 节的原始误点已收口。独立验收把竞技场回放接到真实战斗监督，补齐了两端的三个反例。

| 反例 | 修复前 | 收尾修复 |
| --- | --- | --- |
| 竞技场切换后直接落入局内 | 转场已提交为 `BATTLE`，自有主循环继续识别，未移交监督并超时 | 转场稳定落入局内后立即移交，授权保持关闭 |
| 竞技场监督已确认结算，随后两帧出现迟到开战确认 | 结算回调的抓帧仍在授权窗口内，误点 `dismiss-battle-start-confirm` | 事务型 Runner 在监督返回或抛错时立即关窗，结算读帧只在关窗后执行 |
| 主线从局内启动接力，监督过程中回到队伍页并实际发出 `start_mission` | 接力调用绕过公共移交，监督返回后开战授权仍为真 | 接力复用默认关闭授权的 `_commit_battle`，代点后由其 `finally` 收口 |

三条反例修复前双端共 6 项失败。正向用例仍验证竞技场先切换、再开战、再确认一次。
修复后四个 Runner 与安全回归文件共 **97 passed、4 subtests passed**，退出码 0。
编译、Ruff 和 `git diff --check` 均通过。本轮只复验第一批，使用现有共享夹具，未启动游戏。

额外用两端真实 Runner、监督器和守卫回放狗粮切换后开战、远征准备后直进局内、月塔正常开战，
点击顺序分别为 `switch-to-normal-battle → start_battle → dismiss-battle-start-confirm`、
`prepare-battle`、`battle-start → dismiss-battle-start-confirm`。竞技场点击抛错、监督超时及远征
转场超时后再送两帧迟到确认，均零新增点击、授权已关闭。

最终全量收集到 3815 项，按用例清单分 5 组离线执行，5 组退出码均为 0，合计
**3814 passed、1 skipped、1348 subtests passed、0 failed**。日志在
`runtime_logs/pc_first_batch_review_20261130_162107/`。第一批离线安全验收通过。
英雄合成满刻印页仍按 §10.1 安全阻断，自动换人留待后续。第二批按原执行单另行验收。

## 18. PC 共享迁移剩余工作与最终交接

### 给执行 Agent

继续 `D:/AI/codex/auto_game/auto_game_unified` 当前 PC 共享迁移。第一批安全验收已通过，从 §17 对应代码继续。先读 `AGENTS.md`、本单 §1～§9 和 §17，核对当前 `git status`。保留并复用工作区已有改动，按下面 A～E 顺序完成所有可执行工作。某项确实缺证据时，留首个失败和安全结果，继续做其他项。最终一次交矩阵、改动和验证记录，由 Codex 独立验收。

### A. 收口大厅、成就、奖励与支线倒计时

| 项目 | 已有起点 | 还要交的证据 |
| --- | --- | --- |
| 大厅三入口 | `test_navigation.py::test_shared_lobby_entries_emit_the_verified_click_and_confirm_target` 已有两端点击与落点 | 复用三组正例。核对支线、战斗、圣域的正式导航入口分别接到对应路线。缺失、遮挡、灰态或同名异页无点击。优先复用现有反例，确认新回放确实经过同一生产判据。 |
| 成就领取 | `test_shared_pc_scenarios.py::test_achievement_business_completion_offline_replay` 从成就页接力，领一次、关奖励、计数 1 并回大厅 | 用已有大厅和快捷菜单片段接到同一业务回放，使用 `main.run_mode` 的正常大厅开局。落点需与当前动作及分类一致。接力用例保留。相同灰页的内存扰动只说明连续观测，四类分别到达须有相应分类证据，证据不足须明确此项还覆盖到哪一步。 |
| 主线和捐赠奖励 | `test_epic7_story_pc.py::test_shared_bonus_reward_does_not_count_before_the_next_stage`、`test_knights_donation.py::test_shared_support_reward_clears_pending_without_resubmitting` 及第一批反例 | 接入对应路线闭环。奖励经过全局守卫后仍归原路线，主线等下一页成立才计数，捐赠只认本轮待回执支援，迟到也只计一次。未知弹窗保持默认关闭。 |
| 支线倒计时 | `test_epic7_side_story_countdown.py` 已有小时、分钟、结束态、读不到保留旧值，另有历史覆盖图回放 | 用 `main.inspect_side_story_countdown` 的双端正常共享 resolver 从大厅跑到原文落盘并回大厅。核对小时、分钟、结束态、读不到保留旧值和原时间。「观看故事」和开战确认用已有帧在同一共享口径验证。禁止观看、冒险、开战或重复旧坐标。「观看故事」落点无可信返回证据时复用安全停止，具体游戏路径与倒计时业务问题独立登记。 |

### B. 逐路线补齐模拟器已有业务

从 `MODE_SPECS`、`DAILY_TASKS`、桌面目录及 `tests/test_shared_pc_routes.py` 导出范围，和下面 18 条核对。旧盘点 `runtime_logs/2026-11-29-task1-shared-pc-inventory.md` 仅作线索，pytest 节点以当前收集为准。**每条路线都要有一行，每个已有模拟器业务场景都要能追到共享节点或一条具体缺口。** 优先完成全部默认流程，再迁其余已有场景。现有覆盖充分的分支直接引用节点并复跑。沿用模拟器设置、默认值、资源预算、结束条件和收尾；已证实的设置组合继续复用。尚无证据的少见组合登记条件和现有安全行为，继续交付已闭环部分。

| 路线组 | 每条至少验到的业务锚点 |
| --- | --- |
| `story`、`fodder`、`expedition` | 主线过关、结算和续关；狗粮重复挑战与记账；远征出战、结算、公开招募和回入口。第一批开战授权反例保留。 |
| `arena`、`world_boss`、`tower` | 竞技场正常对战、结算及旗帜不足；首领实际出战、领奖及次数耗尽；月塔选装置、层数递进和原合同终点。保留迷惑页与资源门槛。 |
| `side_story`、`moonlight_theater`、`labyrinth_stone`、`activity_story` | 支线按现有期次推进；剧场观看、奖励或票耗尽；迷宫核对进入、目标商品、完成及退出；活动剧情从约定手动起点到现有终点。各路线分别核对计数或自然停机。 |
| `achievement`、`sanctuary`、`knights_donation` | 成就奖励与空态；圣域采收、回执与倒计时；捐赠直接支援及二次确认的回执、每周任务和回大厅。 |
| `pet_adoption`、`penguin_purchase`、`craft_equipment` | 免费领养与默认用品设置；企鹅数量、价格、回执；装备默认材料、部位、制作数量及结果。原合同定义的资源不足与遮挡可安全停。 |
| `shop_refresh`、`hero_synthesis` | 刷书签默认零刷新时仍要验当前货架与目标商品购买，另复用已有刷新的明确授权与回执证据。英雄合成核对普通英雄、SSS 保护、合成或传送回执以及返回；满刻印自动换人如缺共享证据，保留阻断并指出具体缺口。 |

`community` 保留在国服模拟器，PC 排除。`story_star` 保持置灰，普通主线照常跑。`survivor` 保持活动已结束；`activity_story` 按当前约定的入口处理。单账号未出现、现有样本采自一端，都不足以排除共有场景。需要验证次数时可以用一轮回放覆盖单次业务，涉及循环、边界或固定业务量再用对应多轮及默认值用例核对；实际回放量如实记录。

### C. 提交安全阻断的复现证据

**优先查刷书签。** `games/epic7/evidence/shop_refresh.py::ShopRefreshObserver` 当前给 `shared_only` 的观察器关掉 `live_transactions_verified`，`games/epic7/shop_refresh.py` 因此在正常执行时阻断，包括默认零付费刷新。保留闸门，用现有模拟器帧从真实共享装配复现。分别回放誓约、神秘的商品行、同一行按钮、报价、确认、购买回执与扣款证据，并覆盖隔壁行、异类确认框、报价不清和回执不明。交出首个失败节点、识别证据和建议调用位置，由 Codex 处理生产放行。空跑扫描通过与资源风控正确只算各自的验证结果，购买闭环要独立交证据。

同法处理英雄 SSS/满刻印、竞技场购旗、迷宫传送购买和其他扣资源分支。执行 Agent 可写现有场景的离线回放和复现说明。共享事务、付费/确认门槛、资源上限及全局守卫由 Codex 审定和补丁。可直接修的生产范围限于本单 §5A 已授权的导航识别和有反例支撑的机械接线。除非复现证明相关，范围外的生产文件留原样。

### D. 做真实路线串跑的离线每日组合

保留 `tests/test_daily_tasks.py::test_offline_combo_*` 的编排单测。再补一条两端组合，使用 `run_daily_tasks` 配真实 `main.run_mode`、真实段间导航和真实只读倒计时调用，从已有帧最完整的两条可运行路线开始。仅在测试进程注入窗口、抓帧、点击、时钟等外部边界。检查上一条完成并确认大厅后，下一条才进场，路线计数由业务回执产生，段间读取共享素材，末尾巡检只发生一次。失败保留前项已完成量及原编排规则。桌面计划继续筛掉暂停、PC 不可用和已结束项目。若组合只能测到中段，记录实际断点并继续补现有帧覆盖。

### E. 执行与交回标准

1. 用正常入口和生产 Runner、状态机、导航、守卫、收尾验证。回放用真实控件页，收到预期输入后才推进帧，核对区域及动作序列、业务回执、实际计数和终点。意外动作应报错。已有分段测试继续保留。
2. 离线注入现有完整帧。历史 PC 夹具可作为共有场景的输入证据。生产模板只能读共享目录。在 `cv2.imread` 记录实际运行模板读取并清缓存，核对覆盖图读取为零。全程不新增、复制或改写图片，不恢复 `pc/` 覆盖，不启动游戏、不索要补跑场景。共享坐标、阈值和保护无需因平台名称而分叉。
3. 按 §7 从仓库父目录使用 PowerShell 和 `.venv`，每次新 `--basetemp`。先跑改动组及 `test_shared_pc_routes.py`、`test_battle_safety_invariants.py` 等既有边界回归。收尾跑一次全量离线、Ruff、编译及 `git diff --check`。附实际退出码；并行全量须核对收集覆盖无漏项。无需重复跑锚点全库台账。
4. 把结果续写在本执行单，填齐 **路线／设置与入口／已有模拟器证据／双端共享节点／关键动作与回执／完成量与终点／首个缺口**。有默认闭环的逐条标明回执与终点。未完成项写到具体控件、锚点或前后帧缺口，并说明是否仍安全停手。保留真实实机证据的既有状态，生成状态页按仓库规则。
5. 交回变更清单、18 条矩阵、每日组合事件序列、定向与全量命令结果。第一批保持绿，覆盖图读取为零，A～D 的默认业务均有证据后才申请完整离线验收。Codex 会按同一张表独立检查点击、计数、资源授权和收尾，能用现有共享证据解决的关键缺口由 Codex 接手。用户的一次性实机验证可在离线交付后自行安排。

### 18.1 A 组正常入口结果（2026-11-30）

- 大厅支线、战斗、圣域三入口继续复用 `test_shared_lobby_entries_emit_the_verified_click_and_confirm_target` 的双端正例；入口缺失、遮挡、灰态及同名异页反例保留。
- 新增 `test_achievement_normal_lobby_entry_business_completion`：两端均从稳定大厅开快捷菜单，经成就页执行一次 `claim-all`、关闭一次奖励弹窗，真实 Runner 返回 `completed_cycles=1`、`note="领取成就奖励 1 次"`，收尾确认大厅。原接力回放保留。
- 新增 `test_countdown_normal_entry_reads_and_returns_home`：两端各跑小时、分钟、结束态三种读数。真实 `main.inspect_side_story_countdown` 从大厅经支线页、列表进入详情，原文落盘后回大厅；未点击观看、冒险或 `start`。小时与结束态走快捷菜单→酒馆→大厅，分钟页可返回大厅。读不到时保留旧读数及原时间继续由既有 `test_inspect_keeps_the_last_good_reading_and_its_stamp_when_unreadable` 守护。
- 主线和捐赠已有奖励归属、下一页才计数、迟到不重复回执等分段反例；本轮未把这些片段冒充完整默认闭环，完整闭环状态见最终矩阵。

### 18.2 C 组安全阻断结果（2026-11-30）

`tests/test_shared_pc_safety_gates.py` 共 26 项，双端 Ruff 与单文件测试退出码均为 0。

- 刷书签首个失败动作在 capture 之前：真实 `get_mode("shop_refresh")`、`ShopRefreshObserver`、`ShopRefreshRunner` 在 `shared_only=True`、`live_transactions_verified=False` 下，即使 `max_cycles=0` 也抛出「目标商品和购买价格尚未通过当前客户端实证，已禁止实跑消费；请先完成誓约和神秘的当前客户端截图验收」。真实 capture、点击、滑动均为 0，保护未放宽。
- 誓约与神秘商品行在两端均能识别同一行购买按钮和售罄回执；模拟器确认弹窗可读报价 184000 / 280000，共享 PC 的确认弹窗仍为 UNKNOWN、无报价、无确认点，交易保持关闭。
- 隔壁行按钮、异类确认框、报价不清均拒绝；真实模拟器 Runner 只在售罄回执后扣款，回执不明时确认仅一次且不扣款、不重复提交。
- 英雄 SSS 在模拟器跳过，共享 PC 因缺少 `rating_sss_list` 在装配期失败关闭；满刻印两端均无危险动作。竞技场天空石购旗缺少右侧报价时抛 `TicketExhausted`，零点击、购旗计数为零。迷宫未武装的传送/购买弹窗只取消，不传送、不购买。
- 上述节点均记录并断言生产模板读取，`templates/**/pc/**` 覆盖图读取为零；未修改任何生产保护。

### 18.3 D 组真实每日组合结果（2026-11-30）

`tests/test_shared_pc_daily_combo.py` 两端各 1 项，结果 `2 passed`，退出码 0。

组合从真实 `main._run_daily` 进入，使用真实 `run_daily_tasks`、`main.run_mode`、导航、全局弹窗守卫、Runner、状态机、段间探针和 `inspect_side_story_countdown`。测试仅替换窗口 capture/click/back/swipe、时钟、账号读取、诊断写图与外部通知。

实际事件顺序：

1. `achievement` 从大厅进入，领取 1 次，真实回执后 `模式=achievement 收尾=已回到首页`。
2. 段间探针读取大厅，记录 `段间检查=已在首页`，之后才出现 `模式=圣域收菜 状态=导航完成`。
3. `sanctuary` 领取两行当前可领产出，真实 Runner 完成 1 轮，回执为精灵之森三行产出与照料均已处理，再确认大厅。
4. 末尾只读巡检一次，进入普通支线详情读到「剩余 11 天 51 分」，未提交开战，随后回大厅。
5. `_run_daily` 两端均返回 0；汇总包含两条完成回执与倒计时原文。模板读取台账非空且 PC 覆盖图读取为零。

### 18.4 已完成的定向验证（2026-11-30）

| 命令范围 | 实际结果 | 退出码 |
| --- | --- | --- |
| `test_shared_pc_routes.py`、`test_shared_pc_scenarios.py`、`test_shared_pc_safety_gates.py`、`test_shared_pc_daily_combo.py`、`test_battle_safety_invariants.py` | 121 passed | 0 |
| `test_shared_pc_routes.py`（改名后单独复跑） | 38 passed | 0 |
| `test_navigation.py`、`test_epic7_story_pc.py`、`test_knights_donation.py`、`test_epic7_side_story_countdown.py`、`test_global_popups.py`、`test_global_popups_pc.py`、`test_daily_tasks.py` | 528 passed，149 subtests passed | 0 |
| 默认业务与明确帧缺口回放 `test_shared_pc_business_replay.py`（最终文件重跑） | 12 passed，10 skipped | 0 |
| 当前 `repeat` 路线 `test_epic7_repeat.py`、`test_repeat_runner.py` | 22 passed | 0 |
| 共享安全阻断 `test_shared_pc_safety_gates.py`（最终复跑） | 26 passed | 0 |
| 剩余路线 `test_shared_pc_remaining_routes.py`（最终稳定版） | 18 passed，2 skipped | 0 |

所有 pytest 均从 `D:/AI/codex/auto_game` 使用上级 `.venv/Scripts/python.exe`、每次新 GUID `--basetemp`。Ruff、compileall 与 `git diff --check` 已通过；全量离线结果在最终验收段单独记录。剩余路线的 2 个 skip 均为 `labyrinth_stone` 双端节点，原因是商店真实滚动序列帧缺失；其余 18 项通过。

### 18.5 已闭环的默认业务回放（2026-11-30）

以下节点均在 `tests/test_shared_pc_business_replay.py`，使用真实 `main.run_mode` 与生产 Runner/导航/守卫/收尾，仅替换窗口边界；每个节点同时参数化 `emulator` 与 `pc`。最终文件重跑为 `12 passed, 10 skipped`，退出码 0；跳过项均为明确帧缺口，不冒充业务完成。

| 路线 | 设置与入口 | 关键动作 | 真实回执、计数与终点 |
| --- | --- | --- | --- |
| `activity_story` | 当前活动约定的手动剧情入口，默认集数 | `start_activity_story → skip → skip_confirm`，两段后进入已看完页 | 真实 Runner 完成 1 轮并资源耗尽，日志「本期活动剧情已看完」，正常回大厅；未改变已结束活动状态 |
| `sanctuary` | 默认圣域，大厅左栏入口 | 进入精灵之森，领取企鹅与泉水两行，各关闭一次奖励弹窗，再收尾 | 完成 1 轮，回执「精灵之森三行产出与照料均已处理」，确认大厅 |
| `pet_adoption` | 默认免费领养与用品设置，快捷菜单入口 | 打开领养弹窗后按现有付费页安全关闭，进用品商店并滑到底 | 完成 1 轮，回执「3/3 行在冷却或本周已购入」，未发生购买，确认大厅 |
| `penguin_purchase` | 默认圣域企鹅祭坛，数量拉到现有上限 | `open-altar → open-quantity → set-max → buy → close-complete` | 真实回执「已购入 50 只企鹅，共 1 轮」，确认大厅 |
| `craft_equipment` | 默认材料、部位与 10 件数量，快捷菜单工坊入口 | 选猎弓装备与部位，设数量 10，打开并确认制作 | 真实回执「已制作 10 件双足飞龙·武器，共 1 轮，整理方式=不整理」（2026-12-01 订正：旧文写成「报丧妖·戒指」，与 `test_shared_pc_business_replay.py` 的断言不符），确认大厅 |
| `world_boss` | 默认两次首领战，大厅快捷菜单→骑士团入口 | 两轮 `open-team-select → build-team → auto-configure → battle-start → skip-battle`，各领等级奖励并开启全部宝箱 | 真实回执「完成首领战 2 场」，`resource_exhausted=True`，确认大厅；世界首领按战斗回执计数，`completed_cycles=0` |

这些回放均断言动作顺序、点击区域、业务回执、完成量、无收尾警告和零 `pc/` 覆盖图读取。未新增、复制或改写任何图片，未启动游戏。

明确跳过的 5 条双端节点不是通过项：`story`、`fodder`、`expedition`、`arena`、`tower` 均缺少自动战斗页到奖励/结算页之间可由真实 Runner 消费的推进输入；现有自动战斗帧只有 `allowed_action=None` 且无 `auto_point`（月塔另缺点击自动后的自动战斗帧）。保护保持开启，首个缺口与前后帧逐项写入测试跳过原因，最终矩阵单独标明。

### 18.6 18 条路线最终矩阵（2026-11-30）

执行期间工作树同期将 `fodder` 改名为 `repeat`，并撤销旧四跳导航、改为人工停在关内接力的通用重复刷图。本单保留原 18 条核对口径，但路线名称、注册表和测试均以当前工作树为准；同期改名改动全部保留，未回滚、未提交。

下表中的“双端共享节点”均指本轮新增或复跑的真实 `main.run_mode` 回放；`repeat` 例外，使用当前路线单测加共享装配节点。所有新增回放都在 `cv2.imread` 台账中断言非空读取且 `templates/**/pc/**` 读取为零。

| 路线 | 设置与入口 | 已有模拟器证据 | 双端共享节点 | 关键动作与真实回执 | 完成量与终点 | 首个缺口 |
| --- | --- | --- | --- | --- | --- | --- |
| `story` | 默认状态机，从 `complete` 剧情完成页接力 | `test_epic7_story.py`、`test_story_runner.py`、`test_story_resume.py`、`test_epic7_story_pc.py` | `test_story_default_resume_completion_receipt` | `complete → open-quick-menu → go-tavern`；日志出现「下一关入口」 | `completed_cycles=1`，确认大厅 | 完整战斗段仍缺自动战斗页到奖励页的可输入推进帧；本轮只证明完成页计数与收尾 |
| `fodder` → `repeat` | 当前 `repeat`：人工停在辅助队伍/队伍编成/战斗/结算页，默认轮次，不导航、不收尾 | `test_epic7_repeat.py`、`test_repeat_runner.py`、`test_quick_battle_route_integration.py` | 当前路线 22 项单测；`test_shared_pc_routes.py` 的 PC 共享装配；**2026-12-01 补** `test_repeat_default_battle_to_replay_receipt` 双端真实窗口回放 | 现有单测覆盖 `select_team → start_battle → dismiss_clear → confirm_results → replay`；两轮只点一次 `replay` | 当前合同终点为重开页，`completed_cycles=2` 的 Runner 单测通过；PC 装配不读覆盖图 | 旧 `fodder` 四跳闭环已按同期改名撤销；**2026-12-01 起双端真实窗口回放已补齐**（队伍→开战→战斗等待→CLEAR→结算→重开页，见 §18.8 C） |
| `expedition` | 默认状态机，从空传单页接力 | `test_epic7_expedition.py`、`test_expedition_runner.py`、`test_expedition_resume.py` | `test_expedition_default_empty_posters_terminal` | 空传单页返回、远征主页返回、快捷菜单回酒馆；日志「没有可用的通缉传单」 | `completed_cycles=0`、`resource_exhausted=True`，确认大厅 | 出战、结算、公开招募完整链缺自动战斗推进帧；本轮只证明空传单自然停机 |
| `arena` | 默认状态机，从结算页接力 | `test_epic7_arena.py`、`test_arena_runner.py`、`test_arena_resume.py` | `test_arena_default_result_confirmation_receipt`；购旗安全门见 C 组 | `confirm-result → open-quick-menu → go-tavern`；结果摘要含「胜」，回到对手列表 | `completed_cycles=1`，确认大厅 | 完整对战缺自动战斗页到结算页推进帧；天空石购旗仍因缺报价证据失败关闭 |
| `world_boss` | 默认两次首领战，大厅快捷菜单→骑士团入口 | `test_world_boss_runner.py`、`test_world_boss_resume.py`、`test_world_boss_evidence.py` | `test_world_boss_default_two_battle_receipts`；`test_shared_pc_business_replay.py` 另有完整大厅入口版 | 两轮选队、自动编成、开战、跳过、等级奖励、全部开箱、确认；日志「完成首领战 2 场」 | `completed_cycles=0`（按战斗回执计）、`resource_exhausted=True`，确认大厅 | 本轮默认两次已闭环；未见额外缺口 |
| `tower` | 默认状态机，从已征服页接力 | `test_epic7_tower.py`、`test_tower_resume.py`、`test_tower_evidence.py` | `test_tower_default_conquered_terminal` | 已征服页返回、快捷菜单回酒馆；日志「征服欧多马顿塔」 | `completed_cycles=0`、`resource_exhausted=True`，确认大厅 | 选装置、层数递进与完整战斗链缺共享帧；另缺点击自动后的自动战斗帧 |
| `side_story` | 默认状态机，从次数耗尽准备页接力 | `test_epic7_side_story.py`、`test_epic7_side_story_chain.py`、`test_epic7_side_story_resume.py` | `test_side_story_default_exhausted_entry_terminal` | 耗尽页快捷菜单→酒馆→大厅；日志「可入场次数已全部耗尽」 | `completed_cycles=0`、`resource_exhausted=True`，确认大厅 | 本轮只证明耗尽入口；全期推进、据点、BOSS 阶梯仍缺完整双端共享帧序 |
| `moonlight_theater` | 默认无免费票页面，大厅支线入口 | `test_moonlight_theater.py` | `test_moonlight_theater_default_no_ticket_cancel_and_closeout` | 进入剧场、翻到无票列表、打开购买弹窗后取消、翻回并收尾；日志「本周结束」 | `completed_cycles=0`、`resource_exhausted=True`，确认大厅；未买票 | 有免费票时的观看、奖励领取段无本轮共享帧；安全取消路径已闭环 |
| `labyrinth_stone` | 默认迷宫购买并放弃路线 | `test_labyrinth_stone.py`；C 组未武装弹窗反例 | `test_labyrinth_stone_default_real_purchase_and_giveup_receipt` 两端明确 skip | 无可信完整动作回执；未武装传送/购买弹窗仍只取消 | 未计数、未传送、未购买，保护保持 | 缺商店真实滚动后的序列帧；现有 `shop_mostly_bought` 不能证明三次 `scroll-shop` 的页内视觉变化 |
| `activity_story` | 当前活动约定的手动剧情入口，默认集数 | `test_epic7_activity_story.py` | `test_activity_story_default_manual_start` | 两段 `start_activity_story → skip → skip_confirm`；日志「本期活动剧情已看完」 | `completed_cycles=1`、`resource_exhausted=True`，确认大厅 | 当前活动默认流程已闭环；已结束活动状态未改变 |
| `achievement` | 默认大厅入口 | `test_achievement.py`；原接力回放保留 | `test_achievement_normal_lobby_entry_business_completion` | 大厅→快捷菜单→成就；一次 `claim-all`、一次 `close-reward-popup` | `completed_cycles=1`、`note="领取成就奖励 1 次"`，确认大厅 | 四类分别到达的完整分类证据仍复用既有分段测试，未用单次回放冒充 |
| `sanctuary` | 默认圣域，大厅左栏入口 | `test_sanctuary.py` | `test_sanctuary_default_claim_receipts_and_closeout` | 进入精灵之森，领取企鹅、泉水两行并各关一次奖励弹窗 | `completed_cycles=1`，回执「精灵之森三行产出与照料均已处理」，确认大厅 | 本轮默认可领两行已闭环；其余行状态复用既有夹具 |
| `knights_donation` | 默认状态机，从骑士团主页接力 | `test_knights_donation.py`、`test_knights_donation_resume.py`、`test_knights_donation_pc.py` | `test_knights_donation_default_support_and_weekly_receipts` | 请求支援、选花、确认、直接支援、关闭奖励、领取周任务；`confirm-support` 恰好一次 | `completed_cycles=1`，回执含「逐行支援与每周任务奖励已处理」，确认大厅 | 本轮从主页接力；大厅到骑士团的完整导航复用既有共享导航测试 |
| `pet_adoption` | 默认免费领养与用品设置，快捷菜单入口 | `test_pet_adoption.py` | `test_pet_adoption_default_no_purchase_receipt_and_closeout` | 打开领养弹窗后按付费页安全关闭，进用品商店并滑到底 | `completed_cycles=1`，回执「3/3 行在冷却或本周已购入」，未购买，确认大厅 | 本轮默认无购买路径已闭环；实际付费领养仍保持默认不执行 |
| `penguin_purchase` | 默认圣域企鹅祭坛，数量拉到现有上限 | `test_epic7_penguin_purchase.py`、`test_penguin_purchase.py` | `test_penguin_purchase_default_fifty_receipt_and_closeout` | `open-altar → open-quantity → set-max → buy → close-complete` | 回执「已购入 50 只企鹅，共 1 轮」，确认大厅 | 本轮默认上限购买已闭环 |
| `craft_equipment` | 默认材料、部位与 10 件数量，快捷菜单工坊入口 | `test_epic7_craft_equipment.py` | `test_craft_equipment_default_ten_item_receipt_and_closeout` | 选猎弓装备与部位，设数量 10，打开并确认制作 | 回执「已制作 10 件双足飞龙·武器，共 1 轮，整理方式=不整理」（2026-12-01 订正），确认大厅 | 本轮默认制作已闭环 |
| `shop_refresh` | 默认零付费刷新仍要求当前货架与交易实证 | `test_shop_refresh_runner.py`、`test_shop_refresh_evidence.py`、`test_shop_refresh_resume.py` | C 组 `test_shared_pc_shop_refresh_blocks_before_any_input` 及行/报价/回执反例 | 首个失败在 capture 前；真实 capture、点击、滑动均为 0；错误为「目标商品和购买价格尚未通过当前客户端实证……」 | 未购买、未扣款、未计数；保护保留 | 共享 PC 确认弹窗仍为 UNKNOWN、无报价、无确认点，`live_transactions_verified=False`；由 Codex 接手生产放行 |
| `hero_synthesis` | 默认英雄列表空扫描，大厅快捷菜单入口 | `test_hero_synthesis.py`、`test_hero_synthesis_pc_notice.py`、`test_hero_synthesis_pc_reddot.py` | `test_hero_synthesis_default_verified_empty_scan`（**2026-12-01 起只保留模拟器**）；SSS/满刻印安全门见 C 组 | 打开并关闭筛选，扫描到列表末尾；无 `confirm_synthesis`、无 `confirm_transmit` | `completed_cycles=1`、`resource_exhausted=False`，确认大厅 | **2026-12-01 改判：PC 不可用**（正常入口装配期缺 `rating_sss_list` 失败关闭，见 §18.8 B）；模拟器只证明空扫描，真实合成/传送回执仍缺共享帧 |

矩阵中的跳过与安全阻断均未计作业务完成。`community` 仍排除，`story_star` 仍置灰，`survivor` 仍保持活动结束状态。

### 18.7 最终变更、全量结果与验收状态（2026-11-30）

#### 本轮变更清单

- 修改 `tests/test_shared_pc_scenarios.py`：补成就正常大厅入口、支线倒计时小时/分钟/结束态双端正常入口回放。
- 新增 `tests/test_shared_pc_business_replay.py`：六条默认业务双端回放，以及五条自动战斗推进帧缺口的显式跳过。
- 新增 `tests/test_shared_pc_remaining_routes.py`：九条剩余路线双端业务锚点；迷宫商店滚动帧缺失两端 skip。
- 新增 `tests/test_shared_pc_daily_combo.py`：真实 `_run_daily → run_daily_tasks → run_mode → 段间大厅检查 → 倒计时巡检` 双端组合。
- 新增 `tests/test_shared_pc_safety_gates.py`：刷书签、英雄、竞技场购旗、迷宫未武装弹窗的 26 项安全复现与反例。
- 续写本执行单 §18.1～§18.7。
- 本轮未修改生产代码、未新增/复制/改写图片、未启动游戏、未要求补跑场景。工作树同期进行的 `fodder → repeat` 与活动分组改名全部保留；旧 `test_shared_pc_fodder_replay.py` 已由该同期清理删除，未重新引入。

#### 全量离线结果

命令（从 `D:/AI/codex/auto_game` 执行，使用上级 `.venv`、全新 GUID `--basetemp` 与全新字节码缓存）：

```text
./.venv/Scripts/python.exe -B -m pytest -q --basetemp=<fresh-guid> auto_game_unified/tests
```

实际结果：

```text
6 failed, 3879 passed, 13 skipped, 1345 subtests passed in 2167.49s (0:36:07)
pytest exit code = 1
```

6 个失败节点均不在这轮新增共享回放中，且都指向同期改名未收口：

1. `test_check_gate.py::TargetedSelectionTests::test_shared_story_templates_include_their_consuming_routes`：仍要求旧 `test_fodder.py` 被模板变更选中。
2. `test_desktop_controller.py::DesktopControllerTest::test_expired_event_cannot_be_selected`：仍按旧「活动」分组名调用，当前目录分组名已变。
3. `test_status_doc.py::test_one_row_per_route_has_a_resume_status_and_a_business_verdict`：`repeat` 已改为 `needs_navigation=False`，状态页仍生成旧导航口径。
4. `test_v65_desktop_window.py::test_narrow_window_shows_complete_activity_plan_row`：仍按旧活动分组名取控件。
5. `test_v65_desktop_window.py::test_event_group_emphasises_the_standalone_rule`：仍按旧活动分组名取说明。
6. `test_v65_desktop_window.py::test_selecting_activity_story_checks_the_activity_group`：仍按旧活动分组名取勾选状态。

全量结束后按这 6 个节点 ID 立即复跑，返回 `pytest exit code = 4`、`no tests ran`：其中两个 Qt 节点 ID 已被并行改名删除/改名，pytest 在收集阶段找不到节点。这进一步说明全量运行期间工作树仍在被另一会话修改；该次复跑不计作通过，也未用于覆盖全量失败结论。

#### 静态检查

| 检查 | 实际结果 | 退出码 |
| --- | --- | --- |
| 全项目 Ruff | `All checks passed!` | 0 |
| 全项目 compileall | 通过 | 0 |
| 本轮文件 `git diff --check` | 通过（仅 LF/CRLF 提示） | 0 |

#### 验收状态

- A～D 本轮可执行的共享业务、安全阻断、真实每日组合证据已交付；18 条矩阵逐条写明真实回执、计数、终点与首个缺口。
- 新增回放的模板读取台账均非空，`templates/**/pc/**` 覆盖图读取为零；零新增图片、零游戏启动、零用户补跑要求成立。
- **完整离线验收尚未全绿**：全量退出码为 1，剩余 6 项均为同期 `repeat`/活动分组改名的引用与状态页收口问题，不是本轮共享回放失败。需待并行改名会话收口后，再按稳定工作树重跑全量；本单不把 3879 passed 冒充成全量通过。

### 18.8 第七轮返工（2026-12-01）：成就进度只认执行回执、PC 英雄合成改判不可用、战斗段补齐

本轮只做修复与补证：不提交、不 reset/stash、不启动游戏、不重做 `fodder → repeat` 与「活动 → 单独」改名、不新增任何图片。

#### A. 成就「四类巡检」的进度是假的（阻断项，已修）

**现象**：`test_achievement_normal_lobby_entry_business_completion`、`test_achievement_business_completion_offline_replay` 与每日组合的成就段，整条回放只发出 **1 次** `执行点击 动作=switch-class 坐标=(91, 340)`，随后日志直接 `状态=完成一轮 cycles=1`，另外 3 个分类没有点击、没有对应分类页。

**根因（两条叠加）**：

1. `achievement.py::_frame_key()` 是整帧 8 倍下采样后的 md5 —— **一个像素变了就换 key**，所以「同一帧幂等」这道去重对动画/抖动形同不存在；
2. `_page_action()` 里 `self._visited.add(self._current_class)`、`_current_class = index`、`_switches += 1` 都在**每次决策**时执行，主循环在「等点击转场」期间会重复调用 `next_action`，每换一次 key 就推进一格，三次就把 4 个分类凑满并置 DONE。

**修法（任务书的 (a) + 状态机侧待兑现）**：

| 位置 | 改动 | 作用 |
| --- | --- | --- |
| `achievement.py::_page_action` | 删掉 `_visited.add(...)` / `_switches += 1` / `_current_class = index`；只在挑到未进去过的分类时登记 `_pending_switch = (index, action)` 并原样返回这条动作 | 决策不再改业务进度 |
| `achievement.py::note_action_executed` | 新增：只有 `name` 与落点都与待兑现那条一致时才 `_visited.add` / `_switches += 1` / `_current_class = index` | 分类进度**唯一**推进入口 |
| `achievement.py::_page_action`（③④） | 有待兑现切换时原样再给同一条；刚兑现完那一帧若指纹没变则返回 `None` 只等 | 画面没反应就不切下一个分类（否则白跳过一个分类的奖励） |
| `achievement.py::AchievementRunner._after_action_click` | 点击真正发出后回调 `note_action_executed` | 与 `core/battle_supervisor.py::note_battle_entry_committed` 同一套「只认执行方回执」 |
| `achievement.py` | 删掉 `_MAX_SWITCHES`（收敛已是结构性的：只挑没进去过的分类，每次兑现恰好 +1，最多 3 次） | 不再有「凑数上限」这种看起来有界、实际是假进度的兜底 |

**收工判据没变**：仍是「4 个分类都进去过」（`len(_visited) >= CLASS_COUNT`），不降级成 1 个、也不看角标。

**测试**：

- 新增 `tests/test_achievement.py::test_next_action_never_advances_without_an_executed_click`：同一帧 + 10 张只差 1 像素的变体连续问 `next_action`（不回调执行），断言 `_visited` / `_switches` / `completed_cycles` / `_current_class` 全不变、动作名与落点保持不变。
- 改写 `test_done_requires_all_four_classes_confirmed`、`test_switching_is_bounded`：每一步都由用例扮演 Runner 回调 `note_action_executed`，断言 3 次切换落在 3 个不同分类图标上、之后才 DONE + `cycles=1`。
- 三处回放全部改成**输入驱动**：帧只在收到预期点击后才换（不再按抓帧次数推进主流程），收尾处断言 `switch-class` 恰好 3 次、3 个落点互不相同、`len(clicks)` 与预期区域数一致。

**覆盖边界（如实记录）**：仓库只有一张真实的「全部领取已转灰」整页（`page_grey_pc_live_20261108`），三张分类页只是它的角落像素变体。所以这三处回放证明的是**切换次数与收工条件**，**不证明各分类页面之间的视觉差异**；逐类分类页证据仍是缺口（已写进矩阵）。

#### B. 英雄合成在 PC 正常入口丢了两条判据（阻断项，按 B3(i) 装配期拒绝）

**证据**：`modes.py::_build_hero_synthesis` 原先把 `shared_only` 的 `TemplateDir` 换成普通 `Path`，于是 `build_hero_evidence` 按模拟器口径建画像 ⇒ `templates.pc=False`、`rating_sss_list=None`、`imprint_max_level_notice=None`。旧的安全用例直接 `HeroSynthStateMachine(build_hero_templates(TemplateDir(...)))`，走不到生产装配，所以「装配期失败关闭」对真实入口不成立。

**拍板**：采用任务书 B3 的 **(i) 装配期拒绝**（不选 (ii) 运行期阻塞）。理由：缺判据是配置故障，按全项目「判据型模板缺一张就在开跑前报错」的规矩处理；放到运行期只会让用户在英雄列表上空等超时，比界面直接说「PC 上不可用」更差。

**改动**：

| 位置 | 改动 |
| --- | --- |
| `modes.py::_build_hero_synthesis` | 删掉 `Path(template_root)` 抹平；`shared_only` 原样传下去 ⇒ `_assert_anchor_templates` 当场报 `ValueError: 英雄合成判据锚点缺少模板（该判据会静默失效）：rating_sss_list` |
| `desktop/catalog.py::PC_READY_ROUTES` | 移出 `hero_synthesis` |
| `desktop/catalog.py::_ROUTE_UNAVAILABLE_REASONS` | 新增按路线说明，`unavailable_note()` 优先取它：『PC 客户端无法在合成前确认英雄是否已满 SSS，为避免把满 SSS 的英雄当作材料，本路线在 PC 上不可用。』 |
| `docs/STATUS.md` | 由 `python -m auto_game_unified.tools.gen_status` 重新生成（PC 列变为「未放行」） |

**探针（按正常入口装配，两行输出即实际值）**：

```text
PC  : ValueError 英雄合成判据锚点缺少模板（该判据会静默失效）：rating_sss_list
模拟器: pc=False  rating_sss_list=None  imprint_max_level_notice=None   → 正常装配
```

**用例**：

- `test_shared_pc_safety_gates.py` 两个 `[pc]` 分支改成走生产装配路径 `get_mode("hero_synthesis").build_machine(resolve_template_dir(TEMPLATES, "pc"), ...)`，仍然期望 `ValueError`（断言点名的就是 `rating_sss_list`）。
- 新增 `test_shared_pc_routes.py::test_pc_hero_synthesis_is_refused_and_explained_to_the_user`：名单里没有它、`unavailable_note` 写清业务后果、模拟器侧仍为空串。
- 新增 `test_shared_pc_remaining_routes.py::test_hero_synthesis_pc_normal_entry_is_refused_before_any_frame`：真实 `main.run_mode` 在装配期抛错，**零抓帧、零点击**。
- `test_shared_pc_remaining_routes.py::test_hero_synthesis_default_verified_empty_scan` 只保留模拟器参数（PC 已不放行）。
- `test_shared_pc_scenarios.py` 新增 `test_pc_hero_synthesis_is_refused_before_it_can_touch_a_frame`；原有两条「满刻印页 UNKNOWN / 普通英雄 NON_SSS」的判据回归保留，改用旧 PC 覆盖图口径（`TemplateDir(TEMPLATES, "pc")`）直接构造状态机 —— 它们钉的是**判据本身**，不再冒充生产入口。

#### C. 五条战斗路线：回放装置加「等待型分段」

**结论先行**：这不是产品缺陷，是**回放装置不支持「等待型页面」**。自动战斗页（自动已开）的正确合同就是「不点、只等」。

**装置改动**（`tests/test_shared_pc_business_replay.py`）：

- `Stage` 新增 `wait_captures: int = 0`：抓够 N 次就自动换下一帧；
- 构造时断言「等待型分段不许声明窗口输入」（`wait_captures` 与 `events` 互斥）；
- 跑到一半若在等待段收到 click / swipe / wheel / back，直接判失败并说明「等待型分段（合同=不点只等）」；
- 只有**生产合同等于等待**的页面用它：自动战斗页、转场中间帧、结算/奖励等待；需要点击的页面一律照旧写 `events`。

**逐条结果**：

| 路线 | 本轮新增覆盖到哪一步 | 真实回执 | 终点 |
| --- | --- | --- | --- |
| `story` | 关卡入口 → 队伍 → 自动战斗（等待 3 帧）→ 奖励结算 → 通关 → 下一关入口 | 战斗监督正常返回、`completed_cycles=1`、日志「下一关入口」 | 下一关页 → 收尾回大厅 |
| `repeat` | 队伍 → 开战 → 自动战斗（等待 3 帧）→ CLEAR → 结算 → 重开页 | 日志「完成一轮 cycles=1」 | 重开页（合同规定不回大厅） |
| `expedition` | 自动战斗（等待 3 帧）→ 结算确认 → 胜利结算 → 远征列表 → 返回主页 | `业务完成 cycles=1` | 远征主页 → ESC 回大厅 |
| `arena` | 队伍 → 开战 → 战斗（等待 3 帧）→ 结算（含胜负摘要） | `completed_cycles=1`、`outcome_summary` 含「胜」 | 对手列表 → 收尾回大厅 |
| `tower` | 仍缺「点击自动战斗之后的自动战斗帧」 | — | 保留 skip，缺口见下 |

`tower` 的缺口原文已改写：现有 `battle_manual_auto_icon_dead_zone.png` 只能产生**一次** `enable-auto-battle`；同一张静态帧既当「手动」又当「自动」等于伪造状态变化，所以 `card.png` / `result.png` 之前那一段仍然没有可输入的推进帧。

**顺带补齐的两段**：

- `knights_donation`：回放前面补上「大厅 → 快捷菜单 → 骑士团」两格生产导航（此前直接从骑士团主页起跑，等于跳过了「怎么进去」）。
- `moonlight_theater`：新增有票主干 `list_free → prev-theater → enter-theater → watch-episode → advance-story ×2 → advance-clear → claim-reward → close-reward`，日志「完成第 1 幕」、`completed_cycles=1`、回大厅；无票取消路径原样保留。

#### D. 文档订正与本轮自身的口径修正

- §18.5 / §18.6 的装备制作回执由「已制作 10 件报丧妖·戒指」改为代码实际断言的「已制作 10 件**双足飞龙·武器**」。
- §18.6 里 `repeat` 那行「尚无新增双端真实窗口回放」已过时：本轮补了 `test_repeat_default_battle_to_replay_receipt`（双端），状态页与矩阵同步。
- 成就正常入口回放原先「按抓帧次数换帧」，与另外两套输入驱动装置不一致，本轮统一为输入驱动。
- §18.6 里 `hero_synthesis` 的「PC 能跑到空扫描」不再成立，改判为 PC 不可用（见 B）。

**B 的连带修复（第一次全量跑出来的两盏红灯，均已修）**：

1. `packaging/entry.py::_self_check` 的「路线模板加载」原来按「两个后端都查」遍历，`hero_synthesis[pc]` 装配失败被记成产物缺图。改为与界面同一份名单：**PC 未放行的路线不查 PC 装配**（`PC_READY_ROUTES`），并在明细里写「跳过 N 条 PC 未放行路线」。这与该函数原有的「暂停路线不查」是同一条口径：设计上跑不了 ≠ 产物缺陷。
2. `tests/test_project_layout.py::test_epic7_repeat_fixture_set_exists` 是同期 `fodder → repeat` 改名漏登记：`main_story_clear.png` / `main_story_replay.png` 已被 `tests/test_epic7_repeat.py` 消费，但清点断言还是旧的 11 张。本轮补登记这两张（**不是新增图片**，文件本来就在工作区）。

#### E. 仍然存在的缺口（不计作通过）

| 缺口 | 具体缺什么 | 为什么不能用现有帧替代 |
| --- | --- | --- |
| 成就分类页视觉差异 | 分类 2/3/4 各自的真实页面帧 | 仓库只有一张转灰页；用它的像素变体只能证明切换次数与收工条件 |
| `tower` 战斗段 | 点击自动战斗**之后**的自动战斗帧 | 现有帧是「手动」态；同一张帧既当手动又当自动等于伪造状态变化 |
| `labyrinth_stone` 商店段 | 真实滚动后的序列帧（滚一次、换一批商品） | 现有 `shop_mostly_bought` 只能证明购买后售罄，无法证明三次滚动各自的页内变化 |
| `shop_refresh` 购买闭环 | 当前客户端的誓约/神秘报价与确认页 | 共享 PC 确认弹窗仍为 UNKNOWN、无报价 ⇒ `live_transactions_verified=False`，保护保持开启 |
| `hero_synthesis` 合成/传送 | 共享口径下的合成结果与传送确认帧 | PC 已改判不可用；模拟器侧仍只有空扫描 |

#### F. 一条路线一行矩阵（2026-12-01 现状，替代 §18.6 中同名列的旧口径）

| 路线 | 实际覆盖到哪一步 | 双端节点 | 回执与终点 | 剩余缺口 |
| --- | --- | --- | --- | --- |
| `story` | 关卡入口 → 队伍 → 自动战斗（等待）→ 奖励结算 → 通关 → 下一关 | `test_story_default_battle_to_reward_and_next_stage`、`test_story_default_resume_completion_receipt` | 战斗监督正常返回、`completed_cycles=1`、「下一关入口」、回大厅 | 无（本轮从「只看终止页」推进到完整战斗段） |
| `repeat` | 队伍 → 开战 → 自动战斗（等待）→ CLEAR → 结算 → 重开页 | `test_repeat_default_battle_to_replay_receipt` | 「完成一轮 cycles=1」、终点=重开页（合同规定不回大厅） | 无 |
| `expedition` | 自动战斗（等待）→ 结算确认 → 胜利结算 → 远征列表 → 主页 | `test_expedition_default_battle_to_result_receipt` | 「业务完成 cycles=1」、ESC 回大厅 | 公开招募确认段（`public_confirm`）仍无共享帧，本轮未覆盖 |
| `arena` | 队伍 → 开战 → 战斗（等待）→ 结算（含胜负摘要） | `test_arena_default_battle_to_result_receipt` | `completed_cycles=1`、`outcome_summary` 含「胜」、回大厅 | 段位奖励 / 购旗分支沿用 C 组反例，未在战斗回放里串起来 |
| `tower` | 已征服入口 → 回大厅（原样保留） | `test_tower_default_conquered_terminal` | `completed_cycles=0`、`resource_exhausted=True` | 缺「点击自动战斗之后的自动战斗帧」，战斗→装置→结算整段仍空 |
| `side_story` | 次数耗尽入口 → 回大厅 | `test_side_story_default_exhausted_entry_terminal` | `resource_exhausted=True` | 本期关卡推进、据点、BOSS 阶梯仍缺帧序 |
| `moonlight_theater` | 有票：列表 → 观看 → 剧情 → CLEAR → 领奖 → 关弹窗 → 回大厅；无票：取消路径 | `test_moonlight_theater_default_free_ticket_watch_and_reward_receipt`、`..._no_ticket_cancel_and_closeout` | 「完成第 1 幕」、`completed_cycles=1`、回大厅 | 多幕连看与票耗尽收尾未覆盖 |
| `labyrinth_stone` | 未武装弹窗只取消（C 组反例） | 双端明确 skip | 未购买、未传送 | 商店真实滚动序列帧 |
| `activity_story` | 手动入口 → 两段剧情 → 已看完页 | `test_activity_story_default_manual_start` | `completed_cycles=1`、`resource_exhausted=True` | 已闭环（活动已结束） |
| `achievement` | 大厅 → 快捷菜单 → 成就 → 领一次 → 关一次奖励 → 3 次分类切换 → DONE → 回大厅；接力版同口径 | `test_achievement_normal_lobby_entry_business_completion`、`test_achievement_business_completion_offline_replay`、`test_real_daily_combo_waits_for_lobby_before_next_route` | 3 次 `switch-class` 落点互不相同、`completed_cycles=1`、`note="领取成就奖励 1 次"`、回大厅 | 各分类页面的真实视觉差异（只有一张转灰页） |
| `sanctuary` | 大厅 → 精灵之森 → 两行领取 → 回大厅 | `test_sanctuary_default_claim_receipts_and_closeout` | 「三行产出与照料均已处理」、`completed_cycles=1` | 其余行状态复用既有夹具 |
| `knights_donation` | **大厅 → 快捷菜单 → 骑士团** → 请求支援 → 支援 → 周任务 → 回大厅 | `test_knights_donation_default_support_and_weekly_receipts` | 「逐行支援与每周任务奖励已处理」、`confirm-support` 恰好一次、`completed_cycles=1` | 不同里程碑奖励与支援额度读数变体 |
| `world_boss` | 大厅 → 骑士团 → 两场首领战 → 回大厅 | `test_world_boss_default_two_battle_receipts`、`test_world_boss_default_two_battles_receipt_and_closeout` | 「完成首领战 2 场」、`resource_exhausted=True` | 无 |
| `pet_adoption` | 快捷菜单 → 领养弹窗（付费页安全关闭）→ 用品商店滑到底 | `test_pet_adoption_default_no_purchase_receipt_and_closeout` | 「3/3 行在冷却或本周已购入」、未购买 | 付费领养分支默认不执行 |
| `penguin_purchase` | 圣域 → 祭坛 → 数量拉满 → 购买 → 关弹窗 | `test_penguin_purchase_default_fifty_receipt_and_closeout` | 「已购入 50 只企鹅，共 1 轮」 | 红叶不足时的收尾 |
| `craft_equipment` | 工坊 → 选装备/部位 → 数量 10 → 确认制作 | `test_craft_equipment_default_ten_item_receipt_and_closeout` | 「已制作 10 件双足飞龙·武器，共 1 轮，整理方式=不整理」 | 资源不足与整理分支 |
| `shop_refresh` | 未进 capture 就阻断 | C 组 `test_shared_pc_shop_refresh_blocks_before_any_input` 及行/报价/回执反例 | 零 capture、零点击、零购买 | 当前客户端誓约/神秘报价与确认页 |
| `hero_synthesis` | 模拟器：进列表 → 开关筛选 → 扫描到末尾；PC：装配期拒绝 | `test_hero_synthesis_default_verified_empty_scan[emulator]`、`test_hero_synthesis_pc_normal_entry_is_refused_before_any_frame`、`test_pc_hero_synthesis_is_refused_before_it_can_touch_a_frame` | 模拟器 `completed_cycles=1`、无 `confirm_synthesis`/`confirm_transmit`；PC 零抓帧零点击 | 真实合成/传送回执；PC 满 SSS 判据图（共享素材里没有） |
| `community` / `story_star` / `survivor` | 按原口径排除 / 置灰 / 活动已结束 | — | — | 不变 |

#### G. 自检结果（2026-12-01，均从 `D:/AI/codex/auto_game` 执行，全部使用新 `--basetemp`）

| 检查 | 命令范围 | 实际结果 | 退出码 |
| --- | --- | --- | --- |
| Ruff | `python -m ruff check auto_game_unified` | `All checks passed!` | 0 |
| compileall | `python -m compileall -q auto_game_unified` | 通过（无输出） | 0 |
| `git diff --check` | 工作区全部改动 | 通过（仅 LF/CRLF 提示，非空白错误） | 0 |
| 定向：成就三处回放 + 每日组合 | `test_shared_pc_scenarios.py`、`test_shared_pc_daily_combo.py` | 18 passed | 0 |
| 定向：五条战斗路线与其余路线回放 | `test_shared_pc_business_replay.py`、`test_shared_pc_remaining_routes.py` | 40 passed, 4 skipped（900.42s） | 0 |
| 定向：英雄合成与安全门 | `test_shared_pc_safety_gates.py`、`test_shared_pc_routes.py`、`test_hero_synthesis*.py`、`test_battle_safety_invariants.py`、`test_global_popups*.py`、`test_knights_donation.py`、`test_status_doc.py`、`test_desktop_catalog.py`、`test_ui_copy_style.py` | 639 passed, 123 subtests passed | 0 |
| 全量 | 见下（`--basetemp=/d/Cache/Temp/agt-full-20261201a`） | 待填 | 待填 |

### 18.9 对外试用范围与发布门槛（2026-12-01）

**结论**：当前可交付级别是「路线级离线验收完成、实机未逐条闭环」。对外只能按试运行范围发布，不能把 17 条 PC 可启动路线统一宣称成稳定支持。

**建议对外范围**

| 级别 | 路线 | 说明 |
| --- | --- | --- |
| A 默认场景可直接试用 | 主线、重复刷图、世界首领战、活动剧情 | 默认主链、真实回执、完成量和回大厅均有双端离线回放；矩阵未列缺口。仍按试运行标注。 |
| B 限制开放 | 竞技场、远征、月光剧场、成就领取、圣域收菜、骑士团捐赠、宠物领养、企鹅购买、装备制作 | 默认主链已闭环，但购旗、公开招募、多幕与票耗尽、分类页视觉差异、不同领取行、里程碑档位、付费领养、红叶不足、材料不足等分支未覆盖。用户说明必须写清限制。 |
| C 暂不对外 | 月塔、支线故事、迷宫强化石、刷书签、英雄合成 | 月塔缺自动战斗后的推进帧；支线只验耗尽入口；迷宫缺商店滚动序列；刷书签被消费闸门挡在 capture 之前；英雄合成在 PC 装配期失败关闭。 |
| D 不适用 | 社区签到、活动（已结束）、主线补星 | 社区签到仅国服模拟器；活动已结束；主线补星暂缓。 |

**发布前门槛**

1. 在稳定工作树重跑一次全量离线、Ruff、编译和 `git diff --check`。本单当前只记录了定向绿；§18.7 最后一次全量仍有同期改名收口失败，不能作为发布依据。
2. A 档至少抽两条、B 档逐条做一轮 PC 实机闭环，确认开始页、关键动作、业务回执、完成量和回大厅；未实机通过的路线继续标「试运行」。
3. B 档每条在用户说明中列出未覆盖分支，默认设置保持原合同；涉及购买、开战、传送、制作的分支不得用离线回放代替真实回执。
4. 若要开放 C 档，先补矩阵列出的首个缺口，或由维护者明确接受「只到入口/安全停止」的范围。
5. 2026-12-01 P4 已删除全部 149 张 `pc/` 覆盖图，运行时零读取成立；生产侧仍有 18 处 `is_pc()` 调用、2 处 `if` 真分叉，平台分支清理与打包拒绝未做，暂不能声明「迁移最终收口」。
6. 用户可见说明至少写清：刷书签当前被安全闸门挡住；主线补星暂缓；社区签到仅模拟器；活动已结束。

**今天就要发的最小方案**：保留现有 18 条 PC 可启动入口（含 2026-12-01 放开的英雄合成），但只把 A、B 两档写进对外支持说明；C 档不主动推荐。若要调整界面名单，改 `desktop/catalog.py::PC_READY_ROUTES` 即可。
