---
route: "#129 全量测试提速 · 旧画布逐模块退役与坐标迁移"
status: in-progress
owner: WorkBuddy（接手自上一云端执行器）
started: 2026-12-27
next_step: 先修云端 30eb3599 暴露的骑士团牵连测试（行坐标 y-52、导航旧入口回放与弹窗测试），通过后按依赖顺序迁移剩余模块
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

## 一、现在做到哪一步

- 分支 `perf/129-resume` 已推送至 `30eb3599`，基于 main `790bef13`，工作区干净，无未推送提交。
- 已完整迁移 4 个模块并推送：企鹅购买/圣所复核图（`711d5514`）、装备制作（`270adcab`，另 `30eb3599` 修结果页 OCR 兜底）、骑士团（`58648bac`）。
  每块均做素材逐像素无损裁切核验（`canonical_render_view` 与原图逐像素一致；400 组、304 组、323 组模板/区域对照零差异）。
- **云端 `30eb3599` 定向测试四组全失败**（run `52054728219`），失败全部集中在骑士团素材裁切后的牵连测试与导航回放，
  尚未修完，因此本轮尚无通过记录，正式全量 A/B 与 PR 均未开始。

云端失败清单（run 52054728219）：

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
| 交接前已有提交 `df9d1f1f`、`adb699aa`、`1c3a1499` | 清理四张带按键映射的主线截图并合并已核对重复回放；核对剩余 11 对回放并迁移支线首领原图；铁匠之路直读原图并迁移骑士团复核图 |

## 三、没做完的是什么

- [ ] 修云端 `30eb3599` 的 4 类失败（见上表）：改 `test_knights_support_digits.py` 与 `test_knights_donation_ocr_reading.py` 的行中心坐标（y 569→517、764→712）；`test_global_popups.py` 该用例按原图口径读取；`test_repeated_row_identity.py` 同行坐标/区域改原图；`test_shared_pc_remaining_routes.py` 的 `knights_home` 导航转场需导航模块接受原图帧（或临时兼容旧素材，最终仍需迁导航）。
- [ ] 剩余模块逐块迁移（仍声明 `REFERENCE_SIZE=(1982,1132)` 的模块）：
  `pet_adoption`（19 张素材已验证纯黑边可无损裁；依赖共享 `evidence/shop_purchase.py` 的 `ShopRow/read_shop_row` 层，需与共享层同批改）、
  `expedition`、`labyrinth_stone`、`sanctuary`、`shop_refresh`、`side_story`、`tower`、`world_boss`、`hero_synthesis`、`moonlight_theater`、`story`、`repeat`、`arena`、`navigation`、`account_profile`、`knights_support_digits`（旧常量已改，但共享测试未同步）、`pre_battle`（与 arena 共用）。
- [ ] 36 张黑边含非黑像素的旧素材（主线 20、竞技场 10、导航 6、英雄 3、月光剧场 1，见 issue 清单）：不能补边凑 1920，需从可信原图或实机补证；其中主线的 `bonus_reward/reward/clear/results` 与竞技场普通胜利结算等按 issue 为明确阻塞项。
- [ ] 删除 `tests/legacy_frame_archive.py` 及全部引用；删除 `core/frame_geometry.py` 的旧 API（`render_view`、`to_render_point`、`to_legacy_point`、`clip_legacy_region_to_render`、`compatible_render_roi` 等）；生产代码旧尺寸/旧 API 引用清零（保留非法尺寸拒绝反例）。
- [ ] 全量 A/B：同机同依赖，A=main `790bef13` 基线，B=`perf/129-resume`；刷新 `tools/test_timing/per_file_seconds.json` 后四组预演与实测；零旧画布解码/构造/补边/回缩；通过后建正式 PR。

## 四、下一个人第一步该干什么

```bash
# 在 129-resume worktree（C:/Users/kangkang/Documents/ChatGPT/亚卡助手/129-resume/auto_game_unified）
git log --oneline 790bef13..perf/129-resume
# 先修 4 类失败中的坐标类（y-52），本地验证：
"D:/AI/codex/auto_game/.venv/Scripts/python.exe" -m pytest -q tests/test_knights_support_digits.py tests/test_knights_donation_ocr_reading.py tests/test_repeated_row_identity.py tests/test_global_popups.py -k knights
# 提交（钩子需 Python 3.13.14）：
$env:AUTO_GAME_PYTHON = "D:\AI\codex\auto_game\.venv\Scripts\python.exe"
git commit -m "test: 骑士团牵连测试同步原图行坐标 (#129)" -m "Doc-reviewed: 无变化。"
git push origin perf/129-resume
# push 后云端 tests workflow 自动按 diff 选测（四组定向分片），结果用 gh api 查看
gh api "repos/Kangkangnice/epic7-arky-assistant/actions/runs?branch=perf/129-resume&per_page=2" --jq '.workflow_runs[] | {id,status,conclusion,sha:.head_sha[0:8]}'
```

坐标迁移的最小范式（已验证）：素材用 `frame_geometry.canonical_render_view` 逐像素核验后无损裁切；
证据 REGIONS 统一 y-52（顶边越界时裁到 y=0 并减 h）；右缘超过 1920 的 ROI 裁到 1920；
删除 `content_pixels` 参数与 `content_pixels=False` 分支，统一 `require_render_frame(screen)` + `ContentSearchRegion`；
测试均为原图口径，旧坐标断言 y-52；`modes.py` 的 `build_machine` 与 `build_content_machine` 指向同一工厂；
`docs/maintenance/<路线>.md` 同步措辞（提交信息需 `Doc-reviewed:` 行）。

## 五、坑（试过但没用的）

- `trace_reference_window(screen, screen, rect)` 会把 rect 当**旧坐标**再减 52；已迁原图的模块不能再用它读 ROI，否则 OCR 兜底会静默错位 52 像素（`craft_equipment._visible_result_title` 踩过，改 `trace_content_search` + `ContentSearchRegion`）。
- 素材裁切必须与**全部消费者**同批：骑士团裁切后，共享行识别测试（`test_repeated_row_identity.py`）、OCR 测试（`test_knights_support_digits.py`、`test_knights_donation_ocr_reading.py`）、弹窗测试（`test_global_popups.py`）与回放导航（`test_shared_pc_remaining_routes.py`）全部因旧坐标/旧入口失败；不要以为单模块测试绿就完事。
- `cv2.imread` 在中文路径会返回 None；统一用 `np.fromfile` + `cv2.imdecode`。
- 按后台 Bash/heredoc 传 `\n` 的字符串替换易被写成 `/n` 导致 AssertionError；多行改动优先用 Edit 工具逐处改。
- 云端 `tests` workflow 对同一分支 push 会取消在跑的旧 run（concurrency）；一次推送后等约 10~20 分钟出结果再推下一块。
- 提交钩子强制 Python 3.13.14（`AUTO_GAME_PYTHON` 指向 `D:\AI\codex\auto_game\.venv\Scripts\python.exe`），且提交信息必须有 `Doc-reviewed:` 行。
- 交接前已尝试并回退的半成品：`pet_adoption` 素材/evidence 曾改过又 `git restore` 回退，工作区已干净；该模块下一步需连同共享 `shop_purchase` 层一起改。
