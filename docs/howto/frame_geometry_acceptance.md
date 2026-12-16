---
topic: frame-geometry-acceptance
when: 需要复核 PC 和模拟器的共享画布改造，准备实机检查候选
last_verified: 2026-12-16
review_when: 画布参考尺寸、截图入口、坐标变换或实机放行门槛发生变化
---

# 双端画布治理：实机候选检查

适用于 #171 的**独立候选分支**。先核对 git rev-parse HEAD 与草稿 PR 的候选 SHA；另保留 PR 基线的独立检出。
本清单不授权合并、购买、消耗资源或发布。没有使用实际客户端运行，就不填写「实机通过」。

## 1. 上机前

- 使用项目固定 Python 版本。从仓库父目录执行命令，检出的包目录命名为 auto_game_unified。先确认正常的 PC 窗口模式、客户区 1920×1080；模拟器则只保留要测的一台实例或沿用已有明确 ADB 绑定。不要用调低阈值、改变 DPI 或强拉伸的方式把环境检查变绿。
- 停掉旧助手、其他 Agent、连点器和自动路线。候选与基线不同时运行。若需要查配置和取图权限，先看[实机验证](live_verification.md)的 live_check。生产预检可能校准 PC 窗口或尝试连接 ADB。
- 每条记录写：候选／基线完整 SHA、后端、客户端和页面、客户区／窗口模式、是否遮挡及是否最小化、观察结果。不要公开玩家账号、完整诊断包或设备序列号。

## 2. 先做无游戏输入的检查

在 PC 和模拟器**分别**手动停在大厅。每端先在基线运行原有 live_check，再在候选执行对应一组命令：

~~~powershell
python -m auto_game_unified.tools.live_check --backend pc
python -m auto_game_unified.tools.frame_geometry_check --backend pc --lobby-battle-text
python -m auto_game_unified.tools.live_check --backend emulator
python -m auto_game_unified.tools.frame_geometry_check --backend emulator --lobby-battle-text
~~~

每次只分析当前后端返回的一张旧画布，不启动路线、不发游戏点击或拖拽，也不保存或上传截图。PC 抓图沿用既有实现，窗口若最小化可能被恢复。工具的两种视图不会作为两次稳定画面，也不驱动任务。

| 看什么 | 应看到什么 | 不符合时 |
| --- | --- | --- |
| 画布和内容视图 | legacy=[1982,1132]，content=[1920,1080]；padding_is_zero 与 exact_round_trip 均为 true | 停在这一阶段。不改尺寸、不强拉伸、不切换生产坐标来补救 |
| 逆向换算 | 内容原点 [0,0]，右下角 [1919,1079]；顶部和右侧补边均为 null | 停止后续输入验收，复查坐标域 |
| 大厅文字（仅大厅） | 对照 legacy 与 clipped；若只在旧裁图读到「战斗」，如实报 different | **不放行无补边 OCR。** 单独对照基线在同类场景的表现，不能拿 C0 分歧指认 A 改了生产判断 |
| PC 手动移动窗口后再读 | 尺寸口径不变、旧画布仍零填充；分别记录两次窗口位置 | 若移动导致窗口重建，重新开始；不沿用旧窗口的坐标判断 |
| 秘密商店或迷宫列表 | 手动打开页面，只跑不带 --lobby-battle-text 的检查；人工翻到下一屏可再查一次 | 不代表程序已执行实际拖拽，也不代表购买流程通过 |

支持用本地历史画面复查，无需设备，不写回素材：

~~~powershell
python -m auto_game_unified.tools.frame_geometry_check --fixture auto_game_unified/tests/fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png --lobby-battle-text
~~~

历史图的补边若不是纯黑，可以合法用于原坐标回放，但不能证明当前补边等价。退出码 1 为取图／格式问题，2 为参数无效或旧画布未能无损往返，0 只表示几何检查通过；OCR 分歧在 JSON 里单列。

### 大厅「战斗」候选对照（只读）

大厅可额外加 `--lobby-battle-candidate`。它只比较右栏「战斗」的模板加文字候选，不确认大厅身份，也不会允许点击：

- `legacy` 是现有旧画布路径；`clipped` 是直接裁掉补边的对照。
- `compatible_roi` 只为这块搜索区域补回黑边，不重建整帧。与旧区域逐像素一致才运行，历史画面若在这块补边有像素则标为 `incompatible_historical_padding`。
- `same_candidate` 表示确认位置、模板分和尺度一致；`no_candidate_on_either` 不能当成正例，`compatibility_disagrees` 或 `candidate_outside_content` 时不能迁移。仍须独立核对整页判断、输入位置和双端实机证据。

工具维持旧画布的退出码约定；**退出 0 不代表候选对照通过**，以 JSON 中对应字段为准。既有画布、识别和路线不受此选项影响。

### 大厅判页与拟点击点对照（只读）

在各端分别停在正常大厅、亮色大厅，再手动打开快捷菜单作为反例。每个场景各执行一次对应命令：

~~~powershell
python -m auto_game_unified.tools.frame_geometry_check --backend pc --lobby-battle-navigation
python -m auto_game_unified.tools.frame_geometry_check --backend emulator --lobby-battle-navigation
~~~

工具先对照单个候选，再运行实际导航器的基线和内容坐标试点。试点只替换「战斗」入口的低通加文字兜底；正常模板、其他入口、大厅判据和最后的点击偏移都沿用现行逻辑。候选分支的正常导航只在该处启用局部窗口；旧区域不能逐像素重建时，直接使用原路径。基线对照显式关闭局部窗口。共享画布、其他入口、点击与转场规则不变。它不会执行拟点击点、观察转场或放行实际输入。实机按对应后端运行识别；用 `--fixture` 时可加 `--fixture-backend pc`（默认）或 `emulator`，同一张截图用两种配置不算两端实机证据。

- `same_lobby_and_battle_point`：走到了本次要迁的识别路径，两组都判为大厅且得到相同的内容区拟点位。
- `standard_anchor_not_pilot`：正常识别已命中，没有验到这次要迁的兜底。保留为普通场景对照，不充当亮色正例。
- `not_on_lobby`：两组都没有输出大厅「战斗」点击位置；仅在已知是快捷菜单等反例时计入负例。
- `no_battle_point`、`navigation_disagrees`、`candidate_disagrees` 或 `incompatible_historical_padding`：不能作为试点通过。退出码仍只检查画布往返。


### 能离线核对什么

`tests/test_frame_geometry_check.py` 用存档的亮色大厅和战斗菜单不同页签，复跑远征、月塔、迷宫强化石登记的第一个导航步骤。点击交给内存记录器，使用两帧确认来源和落点；验证旧版与试点的点位、点击次数、目标页一致。将真正命中的局部画面拼入竞技场页面是特意构造的反例：局部识别可命中，但不得提交点击。回放里的来源与落点取自独立存档，不是一趟新实机操作；两种识别配置也不等于两种客户端都已现场通过。

秘密商店和迷宫商店的整块列表指纹、秘密商店的逐行指纹和商品候选搜索，都直接读取内容坐标区，不需要补边。商品候选中心仍按旧画布坐标交给后续同行核对，匹配阈值和交易规则不变。非标准旧帧保留原切片方式。秘密商店用三组实际滚动前、运动中与停止后的存档，核对指纹、变化和稳定阈值；迷宫现有静帧只验证单帧列表指纹，不拿它证明滚动到达。这项改动不改变拖拽、到边界或购买的判据，也不会发出游戏操作。

如有独立 PC／模拟器的已知原始截图，优先用 `--fixture` 回放补证据。只有现有截图不足以覆盖识别兜底，才需要补采对应端的现场画面；实际设备的截图到点击与菜单到达另行验收。

## 3. 实际输入验收

1. **先对照现场和离线输入轨迹。** 基线与候选按同一后端、同一设置和同类页面比较：PC 前／后台点击、移动窗口后点击、拖拽两端、模拟器 ADB 点位、手动停止或异常释放。记录发送了什么、页面实际发生什么；不能用「发出了消息」代替「目标收到动作」。A 没改现有 PC 输入模式，也不承诺拖拽变成全后台。
2. **仅在路线、目标、资源预算、退出条件获准后实跑。** 用项目现有入口，不用任意坐标工具。秘密商店和迷宫会自动买部分商品，刷新设为 0 也可能买当前货架，**不拿它们做零预算拖拽试跑**。没有获准输入场景时，只验上面的只读项并记录「物理输入未验」。
3. **立即停：** 实际点到另一个可交互目标、拖拽起止离开列表、出现与基线不同的抢焦点、尝试未经授权的购买，或停止后仍发输入。先保留记录和原配置，不再试一次；有资源动作则先核对回执。

下一阶段仍需单独核对大厅 OCR、列表「移动／已到底／未响应」和交易的正反例，不使用单次快照放行生产去补边。
