---
route: PC 共享素材离线迁移
status: in-progress
owner: 任务执行 Agent 与验收 Codex
started: 2026-11-29
next_step: 第一批安全修复已交（见 §10），等待独立复验后再按 §4～§6 补第二批业务证据。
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
