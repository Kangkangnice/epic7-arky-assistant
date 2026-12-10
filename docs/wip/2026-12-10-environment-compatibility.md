---
route: 运行环境兼容性与故障自诊断
status: in-progress
owner: 云端 Agent / 实机验证者
started: 2026-12-10
next_step: 云端完整回归、独立审查与实机证据交接
---

# 环境兼容性与故障自诊断专项实施单

> 进行中凭证；专项合并后删除，现行契约归入现有文档。总任务见 [#104](https://github.com/Kangkangnice/epic7-arky-assistant/issues/104)。

## 一、范围与基线

基线 main：`c15f09bb973e8d649dd06925dd061fe15f189633`。四份私有反馈包仅有环境日志和元数据，均未进入游戏任务。历史构建身份、Steam 实际窗口身份和失败现场设备列表尚未取得；不上传原始私有材料，不推断用户区服。既有五个游戏包名保留。并行 PR #98、#76、#96 分别涉及发行、桌面放行、反馈入口，合并前复核交叉影响。

## 二、设计与实施顺序

| 包 | 交付与验收 |
| --- | --- |
| WP01 | 构建时生成身份（版本、完整提交、源码洁净状态、构建标识、时间），不将重打包时 HEAD 冒充来源；关于、环境和任务诊断共用；无证据明确未知。发行工件验收与 #98 对齐。 |
| WP02 | 明确系统/发现/连接/游戏身份/窗口校准/抓帧/输入条件阶段，稳定错误码与用户文案分离，区分未执行、未证实与失败；现有放行条件不放宽。 |
| WP03 | 检测开始即分配编号，保留当次候选、拒绝原因、命令结果、耗时、修复前后事实及证据缺口；限量、脱敏、写盘失败不影响安全停止；导出不重新探测。 |
| WP04 | 以厂商公开接口、同行发现事实及本地证据构建版本化规则清单，记录来源、适用版本和验证状态；不复制受许可约束的实现；规则是候选而非放行依据。 |
| WP05 | 离线评估 MaaFramework Toolkit 发现接口；对比依赖/许可、Windows 工件大小、性能、失败隔离及共享 ADB 副作用。无实测及维护者授权不引入重大依赖。 |
| WP06 | 复用标准 ADB 后端，支持有界候选验证和明确设备状态；优先可信实例配置/已有设备，支持手动路径和本机地址，禁止无关端口扫描、未经确认的共享服务重启和误选目标。 |
| WP07 | PC 发行身份集中声明，保持唯一窗口、权限、尺寸、抓帧及输入契约；Steam 真实进程、标题与窗口属性验证后才纳入可用候选。 |
| WP08 | 默认紧凑界面，失败可展开具体步骤、自助指引、品牌/安装目录引导式连接和高级手动设置；只读诊断不自动点击游戏。 |
| WP09 | 扩展现有 triage_report 工具兼容旧包、环境包和任务包；专项 Skill 按实际构建和证据排查，不以最新代码解释历史构建。 |
| WP10 | GitHub 每周检查固定上游路径变化，输出候选差异和出处；审核、测试后随发行更新，不自动下发或执行上游代码。 |
| WP11 | 正反例、故障注入、历史包回放、Windows CI 打包、真实雷电/MuMu/STOVE/Steam 及原故障用户验证；记录首次通过率、耗时、证据完整率、旧环境回归；未知标待验。 |

阶段门禁：WP01–03 后可准备诊断增强测试候选；WP04–07 提升兼容；WP08–10 降低维护成本；WP11 验收后由维护者授权合并与发布。测试遵循 [0016](../decisions/0016-test-regression-policy.md)，不重复启动全量。云端完成离线可验证开发，实机验证另行交接。

## 三、上游参考与约束

- [MaaFramework Windows 发现](https://github.com/MaaXYZ/MaaFramework/blob/52fbc7384f431d6490fafab71d04e60b785c1be9/source/MaaToolkit/AdbDevice/AdbDeviceWin32Finder.cpp)：版本化进程/路径、实例查询。
- [MaaFramework Python Toolkit](https://github.com/MaaXYZ/MaaFramework/blob/52fbc7384f431d6490fafab71d04e60b785c1be9/source/binding/Python/maa/toolkit.py)：发现接口可行性参考，LGPL-3.0。
- [ALAS 模拟器发现](https://github.com/LmeSzinc/AzurLaneAutoScript/blob/4c00b7dbd68a9be8c88679e5f6c2e370b4bb27b5/module/device/platform/emulator_windows.py)：Python 分层参考，GPL-3.0。
- [MAA 排障规范](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/754140bc54a8cb1db740ec61bfff45dd6721b4a4/.agents/skills/maa-issue-log-analysis/SKILL.md)：证据优先和版本还原，AGPL-3.0。
- [BetterGI PC 发现](https://github.com/babalae/better-genshin-impact/blob/dd8293cbb2d37b822b22001c539a458091dd00f8/BetterGenshinImpact/GameTask/SystemControl.cs)：多候选识别。
- [M9A 连接指南](https://github.com/MAA1999/M9A/blob/3aabaf91d76f12daa24a2b0fcedece2c71057d82/docs/zh_cn/manual/connection.md)：自动与手动兜底。

禁止引入未经许可审查的第三方代码或数据，禁止修改游戏逻辑、识别阈值、模板、资源授权和默认设置。诊断不采集无关进程、凭据、完整环境变量和无关网络信息。支持状态不得超出真实验收证据。

## 四、当前状态与验收

WP01–10 已有候选实现或静态评估，WP11 云端与实机验收未闭环。现行规则、边界及来源见 [环境兼容性](../ENVIRONMENT_COMPATIBILITY.md)。剩余事项以 [#104](https://github.com/Kangkangnice/epic7-arky-assistant/issues/104) 与 [#105](https://github.com/Kangkangnice/epic7-arky-assistant/pull/105) 的实际检查记录为准。

- 完整离线回归、治理门禁、打包及独立评审必须通过；不复用不同源码的测试结果。
- Steam 真实窗口身份与输入、雷电/MuMu 回归、扩展模拟器与独立服务均须实机留证。
- 上游巡检默认分支定时尚未生效，已通过远端五个文件身份比对确认无变化；工作流真实运行待验。
- 具体实机任务见下文；未知不计入通过，不提前合并。

## 五、本地实机交接

仅在云端 CI 通过且维护者同意本地测试后开始。拉取 `feat/environment-compatibility`，确认实际 HEAD 为 PR #105 当前待验候选；使用独立工作树和 Python 3.13.14，不覆盖本机未提交修改。优先下载与待验提交对应的 Windows 打包候选或按发布手册干净构建。测试前记下提交、版本、工件 SHA、客户端版本。

在仓库父目录运行（每种客户端使用独立目录）：

```powershell
python -m auto_game_unified.tools.live_check --backend emulator --record-dir evidence/ldplayer
python -m auto_game_unified.tools.live_check --backend emulator --record-dir evidence/mumu
python -m auto_game_unified.tools.live_check --backend pc --record-dir evidence/pc-standalone
python -m auto_game_unified.tools.live_check --backend pc --record-dir evidence/pc-steam
```

以上不发送游戏点击，但会执行正常预检（PC 校准、ADB 连接）。模拟器可加 `--bound-recheck`（必须指定 `--backend emulator --record-dir <新目录>`），在一次进程内把首次检测确认的连接交给同一生产预检，分别在 `initial/` 与 `bound-recheck/` 留证；首次未确认设备时不再自动发现。此入口仅用于只读绑定复检，不能替代桌面启动复检、Worker 目标传递或输入验证。也必须走候选 EXE 界面检测、复检与日志导出，源码自检与打包实测不互相替代。源码构建身份可能未知，此时附实际 git SHA，不伪造 sidecar。

| 优先级 | 场景 | 验收与证据 |
| --- | --- | --- |
| P0 | 原雷电、MuMu | 每种至少三个冷启动检测、三次正常复检，首次结果/耗时、实际包名、启动身份可读性及一致性、截图及正常任务入口无资源输入与安全停止（经授权）；模拟器重启后旧准入应阻止（若已取得启动身份） |
| P0 | 独立 PC | 真实进程标题、客户区、窗口状态、权限、GDI 取图与授权无资源输入；不改阈值 |
| P0 | Steam | 只采真实相关窗口进程名、标题、窗口类、客户区、最小化状态、客户端版本；预期未放行时保留包；不擅自放行或点击 |
| P0 | 失败反馈原环境 | 同一用户旧/新工件比对，实际错误阶段、版本和首次结果；不要求用户公开私密数据 |
| P1 | 蓝叠、夜神、逍遥、应用宝、AVD | 自动发现、失败后手动连接、复检与诊断；按实际可获得环境测试，不为凑数安装大量模拟器 |
| P1 | 独立 ADB、ModAVD/开发版 | 明确服务端口与目标地址；验证不影响其他 ADB 服务，错误地址阻止且不改选 |
| P1 | 负例 | 游戏未启动、ADB 未授权/离线、错误路径、多个游戏、错误分辨率、PC 全屏/最小化、权限不匹配；不能误放行 |
| P1 | UI 和导出 | 窄窗口单行环境栏、引导式连接品牌及中文安装目录、切换高级设置、检测并连接、保存与恢复自动；失败后成功不覆盖旧失败；诊断与实测一致 |

性能对照：基线与候选按相同冷启动、已连接检测、真实桌面绑定复检三类分别至少十轮交替记录，保留成功/失败、内部检测耗时与外部含导出耗时，不混用；保存原始结构化快照、主机负载及 `triage_report` 的命令耗时汇总。比较次数、累计和最长耗时，缺失或截断单列；没有等价身份与多实例证据前不裁掉回退候选或选定目标的最终身份验证。

输出一份 Markdown 结果矩阵，每条记录时间、环境、版本、工件、首次状态、耗时、错误码、复检、是否实际输入、证据路径和未测试原因。原始包私下交接，公开 Issue 只留脱敏结论；不得改动任务业务、模板、阈值或发行范围。实机发现新身份先提交证据、反例与最小规则变更候选，复验后由维护者决定放行。
