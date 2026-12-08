---
route: 公共架构解耦与复杂度治理
status: in-progress
owner: architecture-agent
started: 2026-12-08
next_step: 复核阶段 00 新口径报告及阶段 01 显式设备绑定回归，继续核对平台依赖
---

# 交接单：公共架构解耦与复杂度治理

## 一、范围与基准

基准为 `bfb9a25ba64a3034ffecd146f01704f2555735e7`，21 条注册路线。前一专项完整离线回归 4299 passed、79 skipped、1357 subtests passed（PR #67，run 47976340268）。不将其视为所有路线的实机通过记录。

当前仅做阶段 00。生产行为、资源规则、默认设置、判据、坐标、重试预算、支持范围均不改。后续分阶段评审，涉及共享契约变更先由维护者确认。

## 二、阶段与交付

| 阶段 | 交付与验收 |
| --- | --- |
| 00 基线 | 固定提交的静态规模、导入关系、潜在环、函数热点、重复体候选；逐条核对调用关系与现有业务回放。静态候选不得直接认定死代码。 |
| 01 平台边界 | 核对现有 Runtime 与设备能力，不另造重复抽象；隔离平台专属 I/O，保持输入、坐标、异常语义及双端回放。 |
| 02 执行框架 | 比较 ModeRunnerBase、TransactionalRunnerBase 和独立循环；仅抽取语义等价能力，保持交易回执和状态提交边界。 |
| 03 导航与弹窗 | 按观察、决策、执行、所有权划分职责；保持优先级、授权、输入和回执。 |
| 04 路线注册 | 减少独立重复声明，核查静态检查与生产安全门槛，不绕过门禁。 |
| 05 模块与资源 | 按内聚职责处理大型模块；测试图片先审引用和可恢复性，不按大小删减。 |

每阶段比较动作序列、状态、次数、回执和退出结果；全量回归、视觉基线和打包按项目既有政策运行。实机需单独验收。不以行数减幅作为成功指标。

## 三、当前证据与下一步

本阶段新增 `tools/architecture_audit.py`：标准库、只读指定 Git 提交，不导入被测源码。报告包含全部 Python 物理行、注释及 docstring 触及行、生产静态导入边、潜在依赖环、平台依赖候选、函数跨度及决策点、相同 AST 函数体候选。条件及延迟导入同样计入静态图，不等同于启动时循环；动态导入、平台调用、近似重复、真实死代码需人工或运行证据复核。

现有反向依赖测试、路线合规工具、视觉基线及回归政策继续使用，不复制业务契约。

- [x] 获取固定基准报告，核对四组静态环的导入位置；重复体仍为候选，尚未证明共享语义。
- [ ] 核对 Windows/ADB/Qt 调用的真实边界、现有适配接口与动态导入。
- [x] 读现有关键路线回放及安全回归，建立动作、回执、停止、收尾的基线入口清单；实机及缺帧范围仍待验证。
- [ ] 对候选死代码与素材逐项核对引用、独立用途及复现价值。
- [x] 给出阶段 01 首批范围及验收入口；尚未开展生产重构。

### 固定基准实测

来源：GitHub Actions run [47982899890](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47982899890)，job 147196241005，基准 SHA 与第一节一致，零 Python 解析错误。

| 范围 | Python 文件 | 物理行 | docstring 触及行 |
| --- | ---: | ---: | ---: |
| 生产及打包 | 143 | 66973 | 6603 |
| 测试 | 201 | 79922 | 6982 |
| 工具 | 55 | 11562 | 864 |
| 总计 | 399 | 158457 | 14449 |

全仓 2127 个 Git 文件、1050676380 字节。生产静态导入边 613，平台导入候选记录 212（含同一导入语句的子模块名扩展，非 212 个独立调用）。候选环 4 组：

| 模块 | 核对结果 |
| --- | --- |
| core/failure_history.py 与 core/runtime.py | failure_history:14-16 的 TYPE_CHECKING 导入，不是启动循环 |
| desktop_qt 包与组件 | __init__.py:11 延迟导入 app；包级静态边保守纳入，不能视作真实启动环 |
| navigation.py 与 vision_calibration.py | navigation:1099 延迟导入 LobbyCalibration；calibration:17 导回导航，检查校准职责及调用时机 |
| route_metadata.py 与 main.py | route_metadata:97-98 在函数内读取 modes/navigation/main；main:49 导入校验器；反向读取 desktop/catalog 是明确结构耦合候选，迁移检查须保留运行安全语义 |

函数热点（决策点为 AST 启发式，非正式圈复杂度）：

| 文件及函数 | 函数行跨度 | 决策点 |
| --- | ---: | ---: |
| hero_synthesis.py:717 next_action | 656 | 118 |
| runner_base.py:675 run | 572 | 113 |
| core/battle_supervisor.py:146 run | 438 | 99 |
| navigation.py:1111 _observe_page | 343 | 67 |
| navigation.py:1715 _transition | 342 | 64 |
| global_popups.py:1813 _find_popup | 375 | 61 |
| side_story.py:1035 _side_decision | 341 | 44 |
| home_return.py:173 return_home_v2 | 297 | 38 |

8 组相同 AST 函数体候选：宠物/圣域 observe_page；活动剧情/支线 observe_battle；骑士团/迷宫/宠物/圣域 _log_cycle_completed；英雄视觉/重复/主线 _scaled_point；打包/发行校验 sha256；骑士团/迷宫 observe_page；社区数字/骑士团数字 glyph_score；骑士团/补星/世界首领证据构建器。不能据此直接合并：需查各函数签名、全局名称、状态副作用和业务语义。

平台边界初查：core/runtime.py:89 已支持回调注入，不应另造平行 Runtime。main.py:225-280 是 PC/模拟器装配点，保留 PC 输入模式/校准及模拟器输入自检。community.py:2614-2647 在路线内检查 Epic7Window 类型、从 Runtime._capture 的 __self__ 推断窗口并自行构造 PortraitChannel；core/portrait.py:17 直接导入 Epic7Window。这是阶段 01 优先核实的具体接缝，不放宽社区仅模拟器的当前支持范围。尚未完成所有动态平台调用及真实设备验证。

### 重复实现语义核查

| 候选 | 实际共同实现与差异 | 后续决策 |
| --- | --- | --- |
| 宠物 / 圣域 observe_page | page_atom_keys、truth、evaluate_strict，按各自 _PAGE_STATES 顺序；证据缺失不等于 false | 可评估提取严格证据选择函数；保留各自顺序和类型 |
| 骑士团 / 迷宫 observe_page | 遍历 profile.atoms 的布尔命中、evaluate；与严格三态组不同 | 不与上一组强制统一；先核对回执及 UNKNOWN 语义 |
| 活动剧情 / 支线 observe_battle | super 结果已有战斗或结算证据则直接返回；否则补判 battle_clear | 可评估共享辅助函数；不让补判覆盖活跃战斗，不迁移锚点 |
| 骑士团 / 迷宫 / 宠物 / 圣域 _log_cycle_completed | 同一日志格式，带 finish_reason；公共基类默认是「完成一轮」而非「完成一遍」 | 可抽取格式化辅助；不能改为基类默认日志，须验证消费者 |
| 英雄视觉 / 重复 / 主线 _scaled_point | 同样按各自 _REFERENCE_SIZE 做两个轴的 round | 优先候选：共享纯几何函数，保留各自参考尺寸及舍入；验证奇数尺寸、边界及双端画布 |
| 社区 / 骑士团 glyph_score | float32 的共享 best_match、非有限值回 0；各自数字解析仍不同 | 优先候选：同尺寸字形评分复用，保留各自分割、阈值和异常策略 |
| build / verify_release 的 SHA256 | 相同流式 1 MiB 分块 | 非运行热点；只有实际维护收益才共享，保持打包独立入口 |
| 骑士团 / 补星 / 世界首领证据构建 | 同构字典构造；各文件 REGION、THRESHOLD、VISUAL_KIND、页面组合与 config_path 不同 | 不合并证据数据；通用工厂若可减少维护点，须保留配置来源及所有值 |

八组函数体已读到真实源码。前两组的三态/布尔语义差异、日志消费者及配置来源决定不能以 AST 同形直接合并。近似重复的两套 Runner 仍需按状态提交边界做专项分析。

### 平台装配与行为回归基线

以现有 Runtime 回调注入为核心，不提前承诺 Android 后端可用。核心层现有反向导入检查保留。阶段 01 先限定社区竖屏装配接缝：

| 当前证据 | 风险与候选处理 |
| --- | --- |
| main.py:225-280 | 统一组装截图、点击、滑动、滚轮、返回、停止、通道自检；PC 校准、输入模式与模拟器自检的差异是真实能力差异，不消除 |
| community.py:2269-2364 | 直接读取并替换 Runtime._capture/_click/_swipe/_back；外层 Runtime 仍负责日志、停止、弹窗守卫。第一步可将原始通道交换机制集中到其所有者；保持现有空通道、干跑、方向回退、异常语义 |
| community.py:2538-2647 | 依赖 Epic7Window、PortraitChannel 与回调 __self__；从同一设备创建竖屏通道的安全约束不能删除。后续候选为装配时显式传递能力，不让路线新建或探测其他设备 |
| community.py:2564-2600 | 入口预点击可能直接走 window.click，失败被忽略，成功等待 3 秒；绕开 Runtime 的路径是单独风险。此项涉及输入/停止语义，不在纯提取批次中顺手修复 |
| core/portrait.py:47-204 | 同设备 ADB 客户端、画幅校验、方向等待、点击坐标；不能把安卓原始坐标和横屏参考坐标混用 |
| community.py:2600 | cmd statusbar collapse 属于模拟器设备能力；旁路失败不阻断主流程，不由游戏状态机解释 |

第一批重构范围：只移动纯方向分派及原始通道接线职责；不更改方向判定、输入次数、回退、等待、资源行为或预点击语义。后续显式设备能力注入属于共享接口方案，完成独立审阅后实施。保留现有社区仅模拟器准入、测试替身兼容及拒绝异设备测试。

| 行为 | 已有回归入口及保留的约束 |
| --- | --- |
| Runtime I/O | tests/test_runtime.py：干跑不发送、缺滚轮通道失败、停止保存帧且不再点、守卫耗时口径 |
| 模拟器 | tests/test_emulator_adb.py：同 PID 不合并设备、serial/坐标、输入及截图失败、标准 ADB |
| PC | tests/test_pc_window.py、tests/test_pc_window_background.py：BitBlt、画布补边、权限、前台确认、后台输入模式、滑动仍前台 |
| 社区通道 | tests/test_community.py 的 ChannelSwitchTests 与通道回归、tests/test_portrait.py：方向锁定、干跑、方向回退、竖屏错误不得走横屏、非模拟器拒绝、坐标边界 |
| 社区交易 | tests/test_community_redeem_receipt.py：仅提交一次、只读取回执、停止后不输入、待对账停止每日任务 |
| 通用战斗与停止 | tests/test_battle_safety_invariants.py、tests/test_manual_stop_propagation.py：开战承诺、禁止离场、人工停止传播 |
| 真实画面业务回放 | tests/test_shared_pc_business_replay.py、tests/test_shared_pc_remaining_routes.py、tests/test_shared_pc_scenarios.py：双后端参数、预期动作及区域、轮次、收尾、回执与资源耗尽；并非所有测试均为真实设备 |
| 组合执行 | tests/test_shared_pc_daily_combo.py：成就领奖与三个分类切换、回大厅确认后才开始圣域、倒计时巡检、动作顺序及共享素材 |

现有回归基准来自 PR #67 的完整通过日志。已读回放中的具体动作与结果断言，例如圣域连续两个领取回执再回大厅；组合回放要求三个不同分类点击、段间确认、倒计时三次输入；迷宫完整滚动交易回放因缺真实序列帧而显式 skip。后续新增能力前先针对这些入口跑行为差异测试，不将旧的绿灯等同于新变更验收。

### 静态审计工具补充

新增静态导入位置分类：module_direct、nested、deferred、type_checking；保留原有全静态图，增加直接模块导入环及具体源码位置。仅识别字面 TYPE_CHECKING / typing.TYPE_CHECKING 的真分支，别名、动态 import、实际运行可达性不在保证范围；直接模块图也可能遗漏包初始化的隐式边。新口径待本批 CI 及后续实测，既有 613 条边和 4 组潜在环仍按原全静态口径。

死代码、近似重复与无引用素材仍不能据此认定可删。阶段 01 不涉及删除；相关候选留到有实际引用证据的批次，不让缺乏删除证据阻挡非删除式平台解耦。

### 阶段 01 首批候选

在阶段 00 基线上独立开展通道接线候选：Runtime 持有四个原始回调的交换；社区仅提供方向分派工厂。原有方向、异常回退、干跑、日志内容、停止检查及守卫均保留；滚轮、唤醒、输入探针未改。缺失属性的错误仍在装配时抛出，文案改为不依赖具体路线。社区的窗口反查、设备绑定、入口预点击暂未改。

阶段 00 动态导入候选扫描已经实现，尚未取得完整新口径报告。阶段 01 此批只做通道接线，不代表整个阶段或基线验收完成。新增 Runtime 装配失败、独立通道与社区停止/守卫回归；CI、实机待验。阶段 00 分支仍独立保留。

### 阶段 01 第二批候选：显式同设备能力

Runtime 可选持有 PortraitBinding，生产装配由 main 对模拟器实跑传入；绑定仅保存回调，不执行设备操作。社区不再读 Runtime._capture、PortraitChannel._window 或导入 Epic7Window，也不自行发现第二台设备。实际竖屏能力、直接横屏预点击和收通知栏均复用同一个窗口。干跑/PC 生产路径不绑定。旧干跑准备路径仍可能从横屏回调取得设备并发送收通知栏命令；本批显式跳过干跑收通知栏，恢复不发送设备输入的约束。

未绑定且无离线替身时拒绝开始；同时存在设备绑定和独立注入通道时拒绝，以避免混用。这是装配准入边界的明确化，需独立验收；不调整实跑入口点击/停止语义、方向探测次数、等待预算、业务和识别参数。直接预点击、收尾直接输入的安全改进另行评审。阶段 01 首批 CI 已通过，第二批待 CI/实机确认。

## 四、下一步命令

在仓库根执行：

```powershell
python tools/architecture_audit.py --ref bfb9a25ba64a3034ffecd146f01704f2555735e7
```

报告不持久化到生产目录；需要存档时使用 Git 忽略的运行日志目录或 PR 证据。阶段合并前将有效结论写回现行文档，移除本交接单。

## 五、限制

当前环境通过 GitHub API 提交，不能宣称本地钩子或实机已执行。一次性基准工作流已取得原始报告；本批移除，不加入长期 CI。审计工具定向测试和 PR 门禁结果另行核实。
