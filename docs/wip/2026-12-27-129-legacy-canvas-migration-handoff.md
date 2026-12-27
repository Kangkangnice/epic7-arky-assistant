---
route: "#129 全量测试提速 · 旧画布逐模块退役与坐标迁移"
status: in-progress
owner: WorkBuddy（接手自上一云端执行器）
started: 2026-12-27
next_step: 圣所、远征已迁移并推送；按 月塔 → 世界首领 → 竞技场 → 导航收口 继续，每块迁移后补跑共享测试与素材门禁。
---

# 交接单：#129 旧画布逐模块退役与测试提速（perf/129-resume）

> 进行中临时凭证，合并进 main 后删除。依据：issue #129「全量测试提速第二阶段」与 2026-12-19 交接单
> `docs/wip/2026-12-19-legacy-frame-cleanup-handoff.md`。

## 本轮与 #171 的区别（先看这段，避免重复劳动）

- **#171 做的是「运行期默认改读原图」**：默认取图不再合成 1982×1132 补边旧画布；路线默认入口切到原图状态机工厂；
  但**参考坐标域仍是 1982×1132**——证据 REGIONS、固定动作点仍按参考坐标声明，在 Runtime 出口换算（纵坐标 -52），
  `frame_geometry` 的 `render_view` / `to_render_point` / `clip_legacy_region_to_render` / `ContentSearchRegion.from_legacy`
  仍被路线与证据读取使用；测试与素材仍走旧画布归档（`tests/legacy_frame_archive.py`）。
- **#129 做的是「把残留的旧坐标域与旧 API 从代码和测试中清零，换取全量测试提速」**：
  逐模块把证据 REGIONS、路线状态机、固定动作点、测试素材与断言改成 **1920×1080 原图坐标域**；
  删除 `content_pixels=False` 双路径与旧尺寸/补边兼容分支；最后删除旧画布归档与旧 API。
  原来全量四组每轮 1062~1488 秒，其中共享业务回放 729 秒、原图门禁 444 秒是主要成本，测试仍大量构造/解码旧画布。

## 月塔阶段：原图生产路径与独立安全覆盖

- 29 张月塔及 PC 月塔夹具均为 1982×1132、上/右边缘全黑；逐张裁成 1920×1080 后重新解码，与原图像素逐一比对 29/29 一致。
- 月塔证据 REGIONS、固定动作点、状态机及工厂使用物理原图。保留现行原图生产路径的同帧暗色手动布局+自动关闭图标+遮盖/结算否决；移除旧布路径和不再使用的独立自动点击状态，实际开关由公共战斗监督执行。
- 独立回放账本：深色手动原图分数 0.9206427932 / 原阈 0.85、自动点 (1689,46)；图标无布局拒绝、暗环无图标拒绝、未确认输入通道安全拒绝、覆盖层否决、合成 FAILED 与 HUD 冲突首帧抑制点击、终局双帧确认、单帧终局不确认、超时无唤醒、跨端原图开关拟动作、体力三锚点及禁购预算、准备页覆盖层优先、直接进三选一、重复选卡与重试冻结，均保留独立断言。
- 月塔核心+重点共享离线 Linux：232 passed / 140 subtests（49.70 秒）；额外跨路线字形、全局弹窗、共享控件与判页 36 passed / 37 subtests（12.96 秒）。先前共享 600 项测试中发现的 4 个 Windows 导入环境问题留正式 Windows CI，不能记为通过。
- 暂时仍在共享 stamina 和 navigation 旧坐标域边界进行明确转换，两模块迁移后必须删除；月塔自身不再生成旧画布。
- 下一阶段：世界首领 → 竞技场 → 导航 → 其他模块。仍需补完整 Windows 共享定向门禁、同库存全量和真实双端连续实机证据。

## 最新接续记录

- 已同步官方 main `756909429f6faaba7e8cffc98646384e1936d4e1`：保留主线安装包下载、匿名统计、PC窗口兼容与ADB修复，唯一双方修改文件 `tools/regression_scope.py` 已核对规则。
- Run 52112803479 的 10 个战斗监督失败在云端 Linux/Python 3.13.5/OpenCV 4.11.0.86 离线回放中 10/10 复现。迷宫 pause ROI 已是原图坐标，却被作为旧坐标再次裁切，导致独立 UI 判据返回 UNAVAILABLE，技能演示不进入观察。修复为直接读取原图 ROI，仅尚未迁移的主线自动战斗 glyph ROI 保留明确转换；测试去掉已迁移 pause ROI 的重复转换。
- 修复后完整 `test_battle_supervisor.py` 71/71 通过（16.04 秒），未改变模板、阈值、安全或结果判断；仍需正式 Windows 定向验证。后续主线模块迁移时移除 story ROI 临时转换。
- 接下来继续月塔、世界首领、竞技场、导航与其他剩余路线逐模块迁移；当前记录不等于完成旧画布退役。

## 一、现在做到哪一步

- 专项分支 `perf/129-resume` 已推送到 `origin/perf/129-resume`，当前包含：
  - 既有提交：`711d5514` 企鹅购买/圣所复核图、`270adcab` + `30eb3599` 装备制作、`58648bac` 骑士团；
  - `36306cc0` 成就四分类与每日组合回放直接核对游戏原图；
  - `d447a43b` 圣所（33 个文件；19 张夹具逐像素无损裁切；受影响回归 946 passed, 4 skipped, 184 subtests passed）；
  - `9d0811f9` 远征（44 个文件；21 张夹具逐像素无损裁切；远征关联 30 个测试文件 1386 passed, 12 skipped, 446 subtests passed）；
  - `459e4f71` 共享护栏补充：`test_safety_fail_closed.py` 全黑负例清单加 `expedition`、`test_vision_backend_scope.py` 迷宫构造去掉 `content_pixels`（82 passed）。
- `tests/fixtures` 尺寸现状：1982×1132 旧尺寸 PNG 393 张，1920×1080 原图 190 张，其他尺寸（竖屏 / PC 窗口等）32 张。
- 原图化共享门禁抽查：`test_project_layout`、`test_anchor_ledger`、`test_vision_backend_parity`、`test_vision_backend_scope`、
  `test_frame_geometry_check`、`test_safety_fail_closed`、`test_default_raw_cutover_gate` 共 272 passed（包含上面的两处修复）。
- 云端定向结果看本次推送的 Actions run；全量 A/B 与正式 PR 尚未开始。

历史云端失败清单（run 52054728219）：

| 分片 | 失败 | 根因定位 |
|---|---|---|
| 1 | `tests/test_knights_support_digits.py`：8 failed | `REAL_ROWS` 行中心仍写旧画布坐标 `(1681,569)/(1681,764)`，素材已裁为原图应为 `(1681,517)/(1681,712)`；`test_the_threshold_sits_between_the_correct_and_wrong_scores` 另有 `zip()` 长度不一致 |
| 2 | `tests/test_knights_donation_ocr_reading.py`：6 failed + `test_shared_pc_remaining_routes.py::test_knights_donation_default_support_and_weekly_receipts[emulator\|pc]` | 同上的行中心坐标；导航转场「快捷菜单 → knights_home 失败」——导航模块未迁移，旧入口对裁成原图的 knights_home 帧识别失败 |
| 3 | `tests/test_global_popups.py::test_knights_weekly_reward_pc_live_frame_is_consumed_by_the_guard` | 读 `epic7_knights_donation_pc/weekly_reward_popup_pc_live_20261204.png` 后仍按旧画布口径裁切/断言 |
| 4 | `tests/test_repeated_row_identity.py`：14 failed | 共享行识别测试用骑士团素材 + 旧行坐标/旧区域（`(1681,569)` 等） |
| quick-checks | 定向计划校验失败 | 四组定向分片未全通过（连带） |

## 二、已经改了什么

| 文件 | 改了什么 / 为什么 |
|---|---|
| `games/epic7/evidence/penguin_purchase.py`、`games/epic7/penguin_purchase.py`、`games/epic7/shared_text.py`、`games/epic7/vision_calibration.py` 等 | 接手另一 Agent 未上传的 27 处改动：企鹅购买与圣所复核图迁到原图坐标域（`REFERENCE_SIZE=(1920,1080)`，REGIONS y-52，去掉「参考坐标→原图」换算），提交 `711d5514` |
| 同上 + `docs/maintenance/penguin_purchase.md` | 同步维护手册口径，提交 `711d5514` |
| `games/epic7/evidence/craft_equipment.py`、`games/epic7/craft_equipment.py`、`games/epic7/modes.py`、`tests/fixtures/epic7_craft_equipment/*.png`（25 张）、`tests/test_epic7_craft_equipment.py`、`tests/test_navigation_craft_content.py`、`tests/test_shared_pc_business_replay.py`、`tests/test_navigation.py`、`tests/test_safety_fail_closed.py`、`docs/maintenance/craft_equipment.md` | 装备制作模块统一原图：素材无损裁切，REGIONS y-52、右缘裁到 1920；删除 `content_pixels` 双路径与 `modes` 双工厂；测试改原图口径（overtime 断言按画面真实状态补 setup）；`30eb3599` 修 `_visible_result_title` 误用 `trace_reference_window`（旧坐标再减 52）改走 `trace_content_search` + `ContentSearchRegion` |
| `games/epic7/evidence/knights_donation.py`、`games/epic7/knights_donation.py`、`games/epic7/knights_support_digits.py`、`games/epic7/modes.py`、`tests/fixtures/epic7_knights_donation/*.png`（14 张）、`tests/fixtures/epic7_knights_donation_pc/*.png`（5 张）、`tests/test_knights_donation.py`、`tests/test_knights_donation_resume.py`、`docs/maintenance/knights_donation.md` | 骑士团模块统一原图：素材无损裁切；16 个 REGIONS、角标区 DOT_ZONES、`SUPPORT_LIMIT_*` 改原图；`_visual_region` 统一 `return region, RENDER_SIZE`；删除 `content_pixels` 双路径；测试假 Runtime 默认 `raw_landscape_capture=True` + `landscape_input_is_content=True`，坐标断言 y-52 |
| 圣所：`games/epic7/evidence/sanctuary.py`、`games/epic7/sanctuary.py`、`games/epic7/navigation.py`（判页分支）、`games/epic7/modes.py`、`docs/maintenance/sanctuary.md`、`tests/fixtures/epic7_sanctuary/*.png`（19 张）、`tests/test_sanctuary*.py`、`tests/test_repeated_row_identity.py`、`tests/test_epic7_penguin_purchase.py`、`tests/test_navigation_raw_capture.py`、`tests/test_navigation_lobby_content_anchors.py`、`tests/test_shared_pc_business_replay.py`、`tests/test_default_raw_cutover_gate.py` 等 | 圣所统一原图坐标域：`REFERENCE_SIZE = RENDER_SIZE`、REGIONS y-52；`CLAIM_ROW_CENTERS=(393,566,739)`、`CARE_BOX=(1622,819,128,43)`；删除 `content_pixels` 分支与 `probe_care_content`；导航判页对 `(1080,1920,3)` 帧直读 `SANCTUARY_FOREST_ROW`；提交 `d447a43b` |
| 远征：`games/epic7/evidence/expedition.py`、`games/epic7/expedition.py`、`games/epic7/modes.py`、`docs/maintenance/expedition.md`、`tests/fixtures/epic7_expedition/*.png`（21 张）、`tests/test_epic7_expedition.py`、`tests/test_expedition_evidence.py`、`tests/test_expedition_resume.py`、`tests/test_expedition_runner.py`、`tests/test_navigation_expedition_*.py`、`tests/test_shared_pc_business_replay.py`、`tests/test_quick_battle_route_integration.py`、`tests/test_battle_safety_invariants.py`、`tests/test_vision_class_transfer.py`、`tests/test_vision_text_mapping.py`、`tests/test_epic7_battle_controls.py`、`tests/test_frame_geometry_pair.py`、`tests/test_global_popups.py`、`tests/test_pc_text_transitions.py`、`tests/test_navigation_tower_home_content.py`、`tests/test_epic7_tower_raw_battle.py`、`tests/test_tower_content_auto_hint.py`、`tests/test_arena_resume.py`、`tests/test_runtime_evidence_diagnostics.py` 等 | 远征统一原图：REGIONS y-52、右缘裁到 1920；删除 `content_pixels` 双路径、旧坐标读取与 `trace_reference_window`；`_measure_match` / `_pixel_window` / `_button_color` / `_locate` 统一 `require_render_frame` + 原图坐标；难度槽、空传单文本区、`wake-campfire-ui` 点改原图；同批迁移共享回放、战斗安全、门禁与导航判页测试；提交 `9d0811f9` |
| `tests/test_safety_fail_closed.py`、`tests/test_vision_backend_scope.py` | 收尾补齐：全黑负例清单加 `expedition`；迷宫状态机构造去掉已删除的 `content_pixels` 参数；提交 `459e4f71` |
| 交接前已有提交 `df9d1f1f`、`adb699aa`、`1c3a1499` | 清理四张带按键映射的主线截图并合并已核对重复回放；核对剩余 11 对回放并迁移支线首领原图；铁匠之路直读原图并迁移骑士团复核图 |

## 三、没做完的是什么

- [x] 骑士团行识别与周结算改用原图验证，捐赠走默认入口。共享回放仍兼容旧导航素材，待导航迁移后删除转换。
- [x] 圣所（`d447a43b`）、远征（`9d0811f9`）迁移完成并提交。
- [ ] 剩余模块逐块迁移（仍声明 `REFERENCE_SIZE=(1982,1132)` 的模块），建议顺序：
  `tower`（月塔）→ `world_boss`（世界首领）→ `arena`（竞技场）→ `navigation`（导航收口，含公共弹窗）；
  之后 `shop_refresh`、`side_story`、`hero_synthesis`、`moonlight_theater`、`story`、`repeat`、`account_profile`、`pre_battle`。
  目前 `navigation.py` 对已迁移模块留有 `screen.shape == (1080,1920,3)` 的就地原图分支（圣所 `SANCTUARY_FOREST_ROW`、远征 `observe_expedition_home_anchors_content`），
  导航收口时应统一成单路径并删掉旧分支。
- [ ] 36 张黑边含非黑像素的旧素材（主线 16、竞技场 10、导航 6、英雄 3、月光剧场 1，见 issue 清单）：不能补边凑 1920，需从可信原图或实机补证；已按用户要求删除主线带映射的 `bonus_reward/reward/clear/results`，这四张不计入待补清单。竞技场普通胜利结算仍需核实。
- [ ] 删除 `tests/legacy_frame_archive.py` 及全部引用；删除 `core/frame_geometry.py` 的旧 API（`render_view`、`to_render_point`、`to_legacy_point`、`clip_legacy_region_to_render`、`compatible_render_roi` 等）；生产代码旧尺寸/旧 API 引用清零（保留非法尺寸拒绝反例）。
- [ ] 全量 A/B：同机同依赖，A=main `790bef13` 基线，B=`perf/129-resume`；刷新 `tools/test_timing/per_file_seconds.json` 后四组预演与实测；零旧画布解码/构造/补边/回缩；通过后建正式 PR。

## 四、继续迁移

宠物领养（19 张）与迷宫（30 张）已使用原图，商品名称、价格、配额和扣减回执共用原图坐标。迷宫 3 张商店图的 14 个商品行已在 PC 和模拟器回放中逐行核对。回大厅原图入口直接复用迷宫的六个定位区；未迁移回放仍依赖参考坐标。

坐标迁移的最小范式（已验证）：素材用 `frame_geometry.canonical_render_view` 逐像素核验后无损裁切；
证据 REGIONS 统一 y-52（顶边越界时裁到 y=0 并减 h）；右缘超过 1920 的 ROI 裁到 1920；
删除 `content_pixels` 参数与 `content_pixels=False` 分支，统一 `require_render_frame(screen)` + `ContentSearchRegion`；
测试均为原图口径，旧坐标断言 y-52；`modes.py` 的 `build_machine` 与 `build_content_machine` 指向同一工厂；
`docs/maintenance/<路线>.md` 同步措辞（提交信息需 `Doc-reviewed:` 行）。

迁移一个模块时，除模块自己的测试外，必须同批检查这些共享消费者（圣所/远征踩过的）：

- 业务回放与门禁：`tests/test_shared_pc_business_replay.py`、`tests/test_default_raw_cutover_gate.py`、`tests/test_quick_battle_route_integration.py`；
- 战斗与安全：`tests/test_battle_safety_invariants.py`、`tests/test_epic7_battle_controls.py`、`tests/test_safety_fail_closed.py`；
- 视觉/证据工具：`tests/test_vision_class_transfer.py`、`tests/test_vision_text_mapping.py`、`tests/test_vision_backend_scope.py`、`tests/test_frame_geometry_pair.py`、`tests/test_runtime_evidence_diagnostics.py`、`tests/test_global_popups.py`；
- 导航与章节转场：`tests/test_navigation_*_content.py`、`tests/test_navigation_raw_capture.py`、`tests/test_navigation_lobby_content_anchors.py`、`tests/test_pc_text_transitions.py`；
- 复用同批素材的其他路线测试（如远征图被塔/竞技场/主线战斗控件测试引用：`tests/test_arena_resume.py`、`tests/test_epic7_tower_raw_battle.py`、`tests/test_tower_content_auto_hint.py`）。

## 五、坑（试过但没用的）

- `trace_reference_window(screen, screen, rect)` 会把 rect 当**旧坐标**再减 52；已迁原图的模块不能再用它读 ROI，否则 OCR 兜底会静默错位 52 像素（`craft_equipment._visible_result_title` 踩过，改 `trace_content_search` + `ContentSearchRegion`）。
- 素材裁切必须与**全部消费者**同批：骑士团裁切后，共享行识别测试（`test_repeated_row_identity.py`）、OCR 测试（`test_knights_support_digits.py`、`test_knights_donation_ocr_reading.py`）、弹窗测试（`test_global_popups.py`）与回放导航（`test_shared_pc_remaining_routes.py`）全部因旧坐标/旧入口失败；不要以为单模块测试绿就完事。远征裁切后同样牵动 17 个其他测试文件。
- 测试里对**已裁原图夹具**再调 `frame_geometry.render_view()` 会报 `expected legacy RGB canvas`；测试辅助应按 shape 判断（`frame.copy() if frame.shape == (1080,1920,3) else frame_geometry.render_view(frame)`）或直接 `.copy()`。
- 双路径对照测试（`raw=(False,)` 参数化、`legacy.next_action` 与 `native.next_action` 对比）在模块迁移后要改单路径；`test_runtime_evidence_diagnostics.py` 的两条圣所诊断用例已改成原图单路径（`save_runtime_evidence_diagnostic` 的旧画布自动换算按 `atom.reference_size == REFERENCE_SIZE` 判断，原图 profile 不再触发）。
- 多路线共用一个测试帧时（`test_quick_battle_route_integration.py`、`test_battle_safety_invariants.py`），只给已迁移路线传 `frame_geometry.render_view(legacy_frame)`，未迁移路线继续收旧画布帧；不要改共享 `fixture()`。
- `Runtime` 必须带 `raw_landscape_capture=True` 才会走原图；否则报「当前通道不接受横屏原图坐标」（`SceneEvidenceUnconfirmed`）或 `expected raw game RGB frame`。回放里更常见的是 `raw_landscape_capture=None`（走真实装配、断言未开启旧模式）。
- `cv2.imread` 在中文路径会返回 None；统一用 `np.fromfile` + `cv2.imdecode`。
- 按后台 Bash/heredoc 传 `\n` 的字符串替换易被写成 `/n` 导致 AssertionError；多行改动优先用 Edit 工具逐处改。
- 云端 `tests` workflow 对同一分支 push 会取消在跑的旧 run（concurrency）；一次推送后等约 10~20 分钟出结果再推下一块。
- 提交钩子强制 Python 3.13.14（在 PowerShell 里先 `$env:AUTO_GAME_PYTHON = 'D:\AI\codex\auto_game\.venv\Scripts\python.exe'`），且提交信息必须有 `Doc-reviewed:` 行。

## 六、2026-12-27 接续状态与原图证据账本

- 已合入 main `75690942` 与 `1121936f`（保留 Hotfix、统计、CNB、PC/ADB 修复）。共享战斗控件已原图化 ROI 被二次换算的问题修复：原来 10 个失败复现后 71 个 battle supervisor 测试通过。
- 月塔 `f1bd48f1`：29 张实际截图无损提取，两个通道共用状态机、定位和安全监督；旧测试独有的遮挡/结算拒绝、两帧控制证据和输入渠道反例保留。定向 232 passed / 140 subtests，另 36/37 项通过；Windows CI run 52136825527 三组通过；第 3 组仅 7 条月塔入口 mock 未接收实际 `original_closeout_page` 参数，本批让替身严格遵循真实签名与未知页兜底语义，待新 CI 验证。
- 世界首领本批：34 张实际历史截图的名义边缘全部为零，提取后逐像素核验；无重采样、伪造或松动业务判据。独立账本 `tests/fixtures/epic7_world_boss/original_expectations.json` 保留 68 组（34 图 × PC/模拟器）迁移前真实生产路径页态、锚点值及落点、业务动作与拒绝行为；同图复验全部等价。亮度单位由旧全帧面积转为原图面积：旧值乘 `(1920*1080)/(1982*1132)=0.924219031352847`，阈值 1.2/1.5 对应 1.1090628376234164/1.3863285470292706；这不是放宽，临界等号及 ±1 ULP 的反例共同证明判据等价。生产代码只保留新单位。局部世界首领 170/171 首轮通过，缺失原图输入标记的单条合成测试修正后在共享回放通过；共享 680/681 首轮通过，最后一条 PC 确认按钮位置断言及遮挡区原图化后单独复验通过。共用导航、体力弹窗仍有临时接口，必须在后续模块迁移时清除。
- 接下来竞技场；非零边缘素材禁止直接裁成原图，应盘点可信历史原始采集或替代实拍覆盖，未获证据的反例保留并记缺口。之后导航及其他路线，最终全量四分片、视觉/打包与同机覆盖账本 A/B，未完成前不得合并 main。

### 竞技场阶段性检查点（不是可合并状态）

- 本批只修改同一分支原图生产路径、真实原图可验证的定向测试与精确测试范围映射；未提交 main。当前月塔/世界首领路径与此前所有 Hotfix 仍保留。竞技场生产匹配、玩家/NPC 页签、头像/积分、结果、旗帜/次数购买拒绝、刷新新批次、周奖励确认及接力使用 1920×1080 原图。跨模块 pre_battle、导航与全局弹窗仍有尚未退役的坐标桥，后续随该模块迁移。
- 35 张可靠实机帧（其中34张原额外边缘逐像素为零，现已无损提取；1张原已是原图）× 两端 70 组；冻结迁移前生产结果于 `tests/fixtures/epic7_arena/original_expectations.json`。独立对照 1960 个锚点、560 条状态/动作、普通/快速结算、接力、遮挡、战斗观察均一致；新增接力明确入口和选中态比较、刷新弹窗背景否决并列独立测试，70帧既有结果不变。实际模式入口、页签、周奖励和新批次确认、购买安全均另做验证。
- 定向 Linux 实跑：原图合同14、积分16、英雄19、快战31、购买回执3、购买收尾11（7子测试）、周奖励护栏8、证据15、段位18，共135通过；Python3.13.5，并非固定 Windows3.13.14 的正式验收。实机两端购买确认关闭点(799/798,833)，快战次数取消(721,762)；刷新有确认、旧阵容、真正新阵容及上限等10组验证（须两行各至少两头像变化，禁止单头像即提交，金币只在新批次确认后计数）。积分真实原图(5,5,5)/(4,4,4615)，12英雄完整实际阵容，空槽/0和多位积分的合成输入只证明解析和负例语义，不是缺失实机原图的替代。
- 高风险缺口：下列10张历史桌面图非零有效边缘，非可信1920×1080原图，仍保留文件不裁切、不加工：`list.png`, `selected.png`, `no_ticket.png`, `battle.png`, `arena_vs_confirm_pc_live_20261102.png`, `rank_confirm.png`, `team.png`, `npc_ranked_list_pc_live_20261203.png`, `arena_purchase_popup_team_pc_live_20261102.png`, `result.png`。历史6张截图实际游戏宽1919像素，原桌面留边/标题不能假定游戏像素；2张旧PC截图全边非零、1张PC NPC疑似插值泄漏，均无证据准许按历史尺寸裁切成原图。必须补拍选中详情/挑战（含重试）、PC VS确认、NPC PC文本版、PC无友情报价旗帜弹窗、零及多位积分与稀疏英雄槽、无胜败字样仅rating锚点的真实场景；同检测器的真实其他截图和合成匹配分数只能说明独立判据语义，不能冒充这些实机正例。
- 未替代的旧真实端到端场景和旧测试保留（`test_arena_runner.py`, `test_arena_raw_settlement_slice.py`, `test_arena_resume.py`, `test_arena_outcome.py`, `test_epic7_arena.py` 等），现阶段不保证通过，正式CI和全量覆盖验收尚不具备。测试语义与真实回放拆分须待源证据/实拍补足后完成，绝不以跳过、降低阈值、删除断言或伪造原图解除门禁。
- Scope精确登记竞技场原图账本及新消费者；未知 JSON 仍阻断。随后导航及其余模块继续；正式四组、视觉/打包、同机同库存覆盖与性能A/B均待完成，禁止提前合并。
- 合批复测：上述9份定向测试连续运行 135 passed, 7 subtests passed in 75.75s，全部已改代码与测试 Ruff 静态检查通过。另发现一张用户私有诊断中的真实原生选中详情截图，PC 共享匹配正例，但该模拟器现场原本就有匹配失败；须先取得公开脱敏夹具授权，复核双端分数，不能据此虚构模拟器识别成功，也未上传此截图。

### 导航阶段性检查点（不是可合并状态）

- 导航自有生产定位、页面判据、点按及滑动统一使用实际 1920×1080 RGB；57 个定位区只保留一个物理坐标表。41张真实历史零边截图无损提取并逐像素重读核对。`original_expectations.json` 冻结52张可靠真实原图×两端104组的页面、5928个定位结果（中心、分数、比例）及大厅文本锚点；18项定向合同全通过（109.24秒）。独立迁移前后53图×两端审计6042锚点，6034结果等价，8个差异均是已有原图竞技场周奖励标题的重复坐标转换修正：正常列表恢复1.0，错误页签可按真实标题和目标页签恢复，PC组队页误匹配消除；正常列表、NPC、刷新弹窗、段位、组队均不触发错误切换。原实际左栏扫描区(0,198,240,700)不变，大厅文字的4类点位不变。
- 原图宠物房确认仍必须同时命中标题和领养按钮，真实加载中及领养遮挡不确认为到达。复验既有竞技场导航接力2项、真实赛季目标选中/未选中/歧义拒绝2项，均通过；精确 scope/跨目录实际消费文件选测90项通过。新增合同覆盖成本约109秒，后续覆盖账本需要审计并收敛真正重复项、不能删真实独立护栏；本阶段计时不是全量性能提升依据。
- 六张非零历史真实整屏 `arena_list`, `arena_mode`, `arena_mode_regular_20261005`, `exit_dialog`, `lobby`, `story_stage` 继续留存且定位/观察严格拒绝非原图输入，不假装这些具体场景已替换。`arena_entry_spring_label_20261221` 是真实400×77局部文字证据，非整屏；不变形。现有独立真实旧版回放仍保留，首次定向复跑44项15通过29失败：其中2项原图赛季双重转换已修复且复验通过，其余仍有过渡期旧消费者、双重转换和非零历史图的实际缺口，正式CI尚不具备。严禁用合成图替换缺失真实旧场景或减弱断言；后续真实替代必须明确场景、判据与取得源的证据。
- 全局弹窗、pre_battle、stamina、home_return 仍在共享边界使用坐标转换，随后迁移并复验导航真实点击；当前已确认PC刷新弹窗背景仍被旧生产 `observe` 判为 arena_ready，而真实错误页签恢复没有点击，属于迁移前既有差异，保留独立覆盖且勿无凭据扩展修复。未完成工具及 Runtime/input 的旧入口删除、全部共享测试、正式全量与覆盖/性能A/B，未合并main。

### 共享开战/体力与重复刷图阶段性检查点

- 共享 QuickBattleDetector 只读原图实际 ROI(900,848,1020,232)，直接返回物理像素；正常/快战冲突、缺少切换控件均不授权，阈值完全不变。真实竞技场原图两端切换(1432,993)、宽按钮(1257,993)均1.0；真实主线宽快速战斗 PC 切换(1863,992)0.98825645、按钮(1691,990)0.91409773，模拟器切换不变且宽按钮不达阈。现在四条路线的监督允许动作和状态机点击点均严格一致且不宣告开战。之前远征直接使用共享 detector 输出的参考点，会较真实切换控件下移52像素；本批修复后真实命中点直接交给物理输入，非修改判据。主线现役原图路径的两种动作命名都必须直接使用物理点，后续主线完整迁移时删临时动作集合。旧生产/回放入口不应重建补边。
- 共享体力三锚点区域更新为物理(400,148,1200,700)、(400,148,700,700)、(760,698,740,250)，世界首领默认及动态证据区、月塔三锚点购买 AND 和部分弹窗否决均用同一区域，避免二次转换。状态记账和预算不变；既有月塔/世界首领/开战安全定向43通过、5子测试，另完整共享开战8通过；本机非固定Windows版本，正式CI待全专项收口。
- 重复刷图15张实机零边帧无损原图化，借用主线两张体力和一张关卡准备实机图也逐像素无损处理，另外共享开战借用主线宽快战原图一张。独立迁移前后21张真实原图×2端42组的9锚点378项、4状态168动作、战斗观察字段逐值零差；两张体力正例物理选择均(741,530)，三个关卡弱证据候选不产生输入。重开保留实际业务落点(1791,994)，不可用裁至原图右界后的 ROI 中心(1760,994)替换。重复刷图自身两份直接测试整合实际共享源码后34通过/14子测试23.59秒；模式工厂单一入口。尚存跨路线旧图测试及主线内部旧证据路径，继续迁移，不以已完成正式验收或可合并状态记录。

### 公共弹窗、秘密商店、月光剧场阶段性检查点

- 公共弹窗53个显式 ROI（顶部/底部相交区按既有真实原图可见范围）、HSV、共享文字、周排名选择亮度与卡片金边、唯一关闭点及补充缘分判据改为一个原图域。完整守卫及轻量商店守卫、只读前景、未知关闭均返回物理点；保持优先级、开战许可、奖励选择、背包满一次后停止、双帧/四次重试/诊断、独立竖屏通道和不支持自定义重试时拒绝输入。网络既有实际重试点(991,514)没有被原图中心替换。正式配置装配提取同一生产纯函数，main仍按路线声明决定奖励收据与开战许可；没有复制守卫分支。35张真实全零边图逐像素原图化；80组真实图（40×双端）及320组授权/轻量组合，冻结前后分类/点位/置信度/异常及只读前景全部零差。最终纯装配合同3/3本机79.26秒，输入/叠层/坏尺寸/背包保护19/19，读前景22/22（首次21通过、发现真实shop API跨模块错误，修复后双帧复验2/2），真实未知关闭等待10秒+诊断2/2，旧两端通用守卫测试从35/171提升至174/180，仅有6个涉及真实非原生选中详情/邻近页的测试保留失败待补真实图。已另保留9条历史非原生负例；不能冒充业务实机正例。周排名三真实截图两种奖励的6项动作/置信度/物理点击锁定，缺卡必须拒绝；正常标签颜色与错页验证不降标准。上述冻结合同与旧同帧双域比较重复，收敛旧重复遍历，保留独有授权与输入回执。
- 秘密商店35张真实历史零边转为原图，与5张真实其他路线宠物商品页/正常页合计40×双端80组冻结观测逐字节一致（2a899930…）；8种实际购买/刷新/错误拒付/滚动场景×双端16组，物理落点、扣费/计数、错误、事务状态全部逐字节一致（77fe8f3b…）。没有改变交易阈值、购买上限/Friendship、错误弹窗拒付、完整槽位和滚动停机规则。独立直接组合362通过，10项main入口必须在Windows正式运行，不作跳过通过；新原图冻结账本及实际消费者精确选测。修正导航对已变更的商店观察器调用为唯一原图接口。商店相关测试及单一模式工厂已整合此分支。
- 月光剧场27张实际零边图逐像素无损，54组双端、432个真实场景（未提交、已看、已领、退出、券/领奖/关闭待回执、券用尽）全部逐字节等价（c043f5ab…）。暗场原图绝对判据1849238暗像素，等价于已生效的历史有效范围，边界测试保留；不降低阈值。独立直接97通过、42子测试、2既有本机诊断skip，唯一PC slider旧实机图非零边待补，保留旧实机测试不跳过；新的原图购买页两端只取消独立保护通过。冻结正式回放2/2通过，副本真实Runtime/新全局守卫领取8/8；整合后实际共享消费者 SideStory 的免费入口ROI(1520,348,140,100)直接读取，模式工厂单一。
- Scope 已纠正现行 pet house/PC 原图两个真实导航竞争页测试消费及原图/raw四项具体路径，普通pet fixture维持route-only，精确登记global/shop/moonlight新清单；114通过28子测试，7项为本机Linux Python3.13.5不满足固定 Windows3.13.14 的正式版本门禁（没有修改门禁或跳过）。合批选测定向及子测试通过，正式 Windows四组尚未通过；依赖原图接口的未迁旧测试/共享入口、home_return、主线/侧线、底层旧API/工具、全部活动文档仍须继续清洁。所有阶段不合并main，最终需完成真实覆盖账本、同机耗时A/B、视觉与打包门禁。

### 回大厅、英雄合成、主线及两条剧情路线阶段性检查点（正式门禁未通过）

- 回大厅统一物理原图读取与动作点，保留页面身份、两帧稳定、120秒总预算与两次动作失效止损；缺有效来源页拒绝输入，不再用整画面像素差代替页面变化。53张真实帧×两端106组冻结原图生产观测（全部锚点、活动、提示、亮菜单与大厅）前后字节相等；新增真实原图合同2项通过。既有直接流程测试中可确认原图的各独立场景更新为原图；旧非零 `exit_dialog.png` 等的独有端到端仍保留待原图证明，不删除假装覆盖。
- 英雄合成整合42张图，其中39真实原图（两端78组）及3既有受控派生负例（6组，60状态动作；来源和像素差异独立登记并校验）。780个真实状态/动作及评级/SSS、Up、筛选、回执、遮挡、星级与安全条件完全等价；24冻结安全帧、6动态轨迹与严格黑屏门槛的双边界测试不降低阈值。独立312通过/4既有本地诊断skip/108子测试，43.30秒；整合的3份派生来源像素测试通过，Ruff全绿。生产原图唯一、工厂唯一，Runtime底层标志最终继续清理。
- 主线本批14份严格零边PNG无损原图化（另1份随回大厅迁移），此前11份已原图，共26份；16份历史非零边仍原样且独立场景尚未核实。主线生产父类、局部手工ROI和物理动作点、配队列表和闪烁黄圈、跳过文字二次确认、开战/回执/无UI动画、防误触指令收敛为唯一原图路径，公共战斗控件直接使用原图ROI，导航按钮按同一契约。实际旧自动兜底点(1690,44)，配队下移物理(1550,588)。原始完整真帧审计在6帧后被执行安全审查中止（未知外联遥测，未重试）；没有最终比较结果，不宣称完整等价。局部纯离线5项配队安全、2项主线证据通过，既有真实非原生回放和OCR尚需正式验收。
- 支线与活动剧情（40份数据：37张全零边恢复原图、3张既有原图逐像素不变；受控派生单独注明）与主线新原图父类一起整合。支线真实旧原图生产基线74组双端/592状态，四关真实序列两端各28帧完成4关；原图本地25 ROI+6公共ROI严格等值、21组阈值与限制结构不变。保留四关冻结原图账本与各业务状态。`map_panel`模板仅去全零30列，保留有效像素。迁移后全量真实/OCR联测因同类未经批准遥测主动停止，不宣称已通过。活动独立迁移前后26组、104锚点、78状态及战斗观察逐字节一致、37通过7子测试；父类合并后的共同回放待正式验证。两个路线单一原图工厂，明确旧共享PC测试、独有非原图实机覆盖与底层接口尚未收口。
- 精确范围新增主线/英雄/回大厅/支线账本；本机新21项scope、2 profile、3派生来源、5配队纯离线通过。当前正式 CI 尚红，历史真实场景不可用合成值代替；禁止合并 main。下一阶段需完整旧测试/工具和底层输入域、正式Windows四组/视觉/包、真实覆盖及同机耗时对照，所有拦截项目保持。

### 原图底层、工厂及诊断工具阶段性检查点（禁止合并）

- Runtime、Action、Runner、BattleSupervisor、共享判据、Matcher/OCR 边界、视觉 trace、诊断与单一 ModeSpec 工厂已经以实际原图通道收敛。横屏 1920×1080、社区竖屏 1080×1920 是两类明确的物理采集与输入合同；错误尺寸、无当前有效采集、越界、方向不一致及独立前景否决不授权输入。Action 持有 frame_size，重试和稳定性签名必须同方向。未知弹窗归档先验证当前原图且只记录 game_content_px。没有恢复旧兼容入口。
- 底层纯离线测试组合185通过/6子测试，BattleSupervisor另56通过（17个真实帧/场景未在此定向运行；三项实际非零旧场景曾显式尺寸拒绝，不算绿色），独立社区/主入口、视觉审计、各路线完整测试仍须Windows。读图、严格ROI、通道方向、同一场景和票据、原始像素归属都保留独立校验；未运行实际OCR审计（此前未知外联被安全审查拒绝），无真输入、无低阈值替换。
- 三张PC战斗HUD实机PNG外部全零，恢复原图逐像素相同，SHA及源证据独立冻结；重复 _probe_wb_chest 旧文件与已存在 worldboss_home_chest2_claimable.png RGB逐像素相同且无调用，删除重复不删业务覆盖。真正非零历史整屏剩33份：竞技场10、导航6、主线16、月光1；保留全部独有回放测试与原图待采事实。视觉清单25项严格更新真实PNG SHA与物理边界，非零原例保留，未重跑真实OCR。
- 集成独立导航、竞技场、全局弹窗测试候选与现行规范文档、只读校准/风险/几何/视觉策略工具。竞技场共180个旧测试函数保留，9份全局弹窗178个函数/339项可收集，独立纯测试14通过；导航173个原测试函数保留。静态校验不等于正式验收。仍有其他测试文件调用已删除的旧辅助API，下一批逐项收口；没有跳过独有测试、没有改main。正式上一轮CI Prepare通过但四个Targeted均失败，不能声称全量门禁、回归性能或发布通过。

### 测试、原图约束及现行规范收口检查点（仍未正式验收）

- 所有现役生产源码、测试读图入口与审计工具只使用实际原图或明确局部像素，删除最后的 tests/legacy_frame_archive.py 和夹具解码自动裁切。保留原图通道错误尺寸、错方向、无有效捕获、来源与提交方向不一致、独立前景否决等反例；真实不合格图的独立业务合同继续硬阻塞，不以替代截图或跳过冒充通过。生产静态扫40文件471个显式搜索框均在原图边界内（469 xywh，另2 x0/y0/x1/y1）。一般局部算法与字形归一化仍是合法局部输入；原图公共模板/数值/色彩/骑士团读数的声明尺寸必须真实一致，不能按近同比例缩放授权。Runtime.require_action_frame 在正式/空跑/transaction实际动作发出前验证已确认方向，真实通道16项/4子测试通过。
- 独立逐像素总账（以冻结 main 为准）：542张外部全零实际旧规格图恢复为原图、3张已声明受控派生源图内容保持逐像素相同、4张既有横屏原图不变、26张竖屏独立输入保留、33份未认证真实图SHA原样；没有图像篡改、伪造或丢失独立业务图。重复世界首领 probe 已确认与现行原图RGB相同，没有独有测试。剩余33宫：竞技场10、导航6、主线16、月光1。追溯原分支 df9d1f1f 另发现主线 reward/bonus_reward 两个真实结算独立场景旧时已删；提交790bef13内原 reward PNG SHA fe39906e58942261e246e587b0051991f59c9ea2d07c7877b06f67c92f6242a7、bonus PNG SHA27feef3c36a3d68879fe94b7f7f4fb43de000aad159537a7b80532a7a28f4146，皆含不可认证的外部像素。补回明确独立模拟业务合同，先关闭额外奖励不增加轮次、接力/对应页动作，再下一关增1；此合同通过，但两端真实正例仍需实际补采并硬门禁。故总待真实源35个独立场景，不能以非原图历史数据或合成场景授权。
- 冻结账本严格验证：竞技场70个battle旧方向元数据移除、72动作显式原图方向；世界首领68 battle、34动作；月光54 battle/51动作；支线四关期次56动作；所有其他历史业务字段递归逐值保持不变，动作点物理有效。三HUD帧原图已认证，新增真实manual_skill_variant独立两锚与第三Pause holdout均达到原门槛；原battle_auto_off源缺失仍保留，不以新增实验假称旧实验通过。
- 测试独立候选审阅：Tower145、Expedition/Arena153、Home/账号31、Story原104及新增三类合同、WorldBoss/迷宫197、导航173、全局弹窗178原测试函数均保留；直接测试候选全部Ruff/编译通过。此候选静态与纯离线实证：9核心套197 passed/6子测试（固定Windows以外Linux，只选已知无外联）；scope108 passed；BattleSupervisor56、Unknown10、Supervisor13、Lobby spectator12、Battle controls可验证23+29子测试，另独立非战斗样本1；各代理额外纯测试/像素源检查及候选分类已记录。此计数有重叠，不能相加宣称全量。原真实图缺证据的测试有意保留失败。禁止实际OCR重试未经批准遥测，正式WindowsCI是下一验收门禁。
- 上一远端8113ff4的CI52163619301 candidate与Prepare通过，4 Targeted在8文件收集失败（desktop_preflight、epic7_battle_controls、epic7_tower、home_return_failure、sanctuary、sanctuary_home_content、unknown_screen、vision_class_transfer），本批全已转换；下一轮需真实CI确认，非业务回归已绿。未完成正式四组、包、视觉全库、独有两端真实补采、同机同库存覆盖及性能A/B。禁止合并main、禁止宣称 #171/#129 完成。历史阶段数据在Git提交中可查。
