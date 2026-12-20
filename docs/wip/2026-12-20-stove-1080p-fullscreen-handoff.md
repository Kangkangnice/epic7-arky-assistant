---
route: STOVE 独立端 1080P 原生全屏后台兼容
status: in-progress
owner: 维护者（发布后实机复核）
started: 2026-12-20
next_step: 维护者在已发布版本用 STOVE 独立端 1080P 显示器复核全屏后台长时间挂机；Steam、前台模式及其他分辨率按第五节边界另行评估
---

# 2026-12-20 STOVE 独立端 1080P 原生全屏兼容交接

对应 Issue #163。codex 于 2026-12-20 上午在 `D:\AI\codex\auto_game_work\pc-163\auto_game_unified`（worktree，分支 `fix/163-pc-1080p`）完成实现与实机验证，因用量上限中断在收尾；本文件补齐交接与提交信息。

## 一、问题与结论

1920 × 1080 显示器上，普通窗口的客户区受标题栏和边框占用，实测只能到 1902 × 1033，达不到助手要求的 1920 × 1080，环境检测以 ENV-PC-004 失败，这批用户无法使用助手。

实机确认的可用路径：游戏内 `Alt+Enter` 切到原生全屏后，客户区与外框均为 1920 × 1080，切后台不最小化，WGC 连续取帧且画面持续更新，后台点击、拖拽、返回生效且不抢前台。据此把**已实测的这一种全屏**纳入支持，其余全屏仍按原安全边界拒绝。决策见 [0024](../decisions/0024-stove-1080p-native-fullscreen-background.md)。

## 二、支持范围（严格按实测）

| 维度 | 支持 | 未支持（保持原限制） |
| --- | --- | --- |
| 客户端 | STOVE 独立端 `EpicSeven.exe`（窗口类 `GLFW30`） | Steam 客户端 `EpicSeven_Steam.exe` |
| 显示器 | 工作区 1920 × 1080 | 其他分辨率、多显示器 |
| 模式 | 后台模式 + 游戏原生全屏 | 前台模式下的全屏 |
| 普通窗口 | 原有能容纳 1080P 的环境不变 | 尺寸始终不符的环境仍拒绝并给提示 |

## 三、改动清单（8 个文件）

- `core/pc_window.py`：把 `_ensure_windowed` 拆成 `_check_display_mode`；新增 `_monitor_bounds`、`_is_stove_1080p`；符合 0024 条件时返回原生客户区并保留最大化状态，其余全屏拒绝。`_PcContentTarget` 增加 `fullscreen` 字段，绑定目标校验显示模式变化即失效；`ensure_render_size` 失败时给出 Alt+Enter 提示。
- `desktop/catalog.py`：`STARTUP_HINTS["pc"]` 更新为支持全屏后台的引导语。
- `desktop/preflight.py`：全屏失败提示改为「未通过检测、切回普通窗口」；识别 Alt+Enter 提示并原样透传。
- `tools/probe_pc_wgc.py`：`_ensure_windowed` 调用改为 `_check_display_mode`。
- 测试：`tests/test_pc_window.py`、`tests/test_pc_window_background.py`、`tests/test_content_target.py`、`tests/test_desktop_preflight.py` 同步新增全屏接受、显示模式切换拒绝、提示文案等断言。

素材、模板、阈值、OCR、缩放、模拟器路径均未改动。

## 四、验证

- 定向测试：292 passed、4 skipped、16 subtests passed（55.91s）。
- 全量回归：420 passed、2 skipped、12 subtests passed（1090.50s）。
- `git diff --check` 干净。
- 实机（用户本机，管理员权限下运行专项脚本，测试账号）：
  - `verify_modes.log` / `verify_native.log`：普通窗口三种调整方式客户区均被限在 1902 × 1033；全屏后客户区与外框均 1920 × 1080。
  - `verify_covered.log`：测试窗口完全覆盖游戏，WGC 取原生帧，后台点击打开大厅菜单、后台返回生效，前台焦点不变。
  - `verify_settings.log`：后台点击进设置、返回大厅生效。
  - `verify_shop.log`：后台进入秘密商店、拖拽滑到底部、返回大厅生效。
  - `verify_route.log` / `verify_navigation.log`：正式「刷书签」路线零刷新跑通，进入商店、扫描、滑底、经快捷菜单回大厅；刷新 0、购买 0、钻石 0。
  - 截图证据：`before/m1/menu/settings/return/shop_top/shop_bottom/shop_exit/after/game.png` 均在该 worktree 上级目录。

## 五、剩余风险与未覆盖

- Steam 客户端、前台模式、其他分辨率与多显示器组合未实测，维持拒绝。
- 全屏窗口失焦后是否持续渲染依赖游戏自身行为；已用绑定目标的显示模式校验在变化时停止，但没有长时间（数小时）挂机的数据。
- 用户主动切换显示模式时，运行中的任务会因目标失效而停止，属预期的安全行为，不是故障。
- 主工作区 `main` 另有一套「移除前台模式选项」的未提交改动，与本专项无关，本次未触碰。

## 六、发布

提交到 `fix/163-pc-1080p`，推送后经 PR 与云端 CI 合入 main；发布后 1080P 的 STOVE 独立端用户即可使用。
