---
route: 运行环境兼容性与故障自诊断
status: in-progress
owner: 云端 Agent / 实机验证者
started: 2026-12-10
next_step: 复核候选版本验证及发现规则，继续连接恢复与安全边界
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
| WP08 | 默认紧凑界面，失败可展开具体步骤、自助指引和手动连接设置；只读诊断不自动点击游戏。 |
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

## 四、当前状态和下一步

已立项并隔离主题分支。WP01 构建身份候选已接入打包、诊断、关于及发行验证；独立身份测试通过，完整 Windows CI、打包与实际界面仍待核。WP02–03 候选已接入手动检测与启动复检、阶段错误码、最近失败快照、ADB 设备与修复事件和 PC 窗口候选证据。尚需核验完整 CI、补充候选版本/路径证据、断电与写盘失败边界验证；WP04–11 未完成。实机证据缺口不阻塞离线诊断工作。验证前不宣称支持。

### WP04–06 当前候选

规则清单首批覆盖雷电、MuMu 旧版及 NX、蓝叠、夜神、逍遥、AVD、Androws 的可执行文件名和相对安装线索。原有回环监听进程范围不扩大；未知环境保留 PATH 与有界安装根扫描。基于上述固定 MaaFramework 源码中的可观察文件名、目录布局及本项目已有进程名独立实现，未复制其发现算法。每项都是待实机验证的候选，不能作为支持声明。版本探针只执行 adb version；无效候选回退，不通过反复切换 ADB 服务来寻找游戏。设备连接恢复及实际端口策略仍待后续治理。

### WP05 静态选型结论与 WP06 当前边界

MaaFramework 的 Python Toolkit 调用原生动态库（Windows MaaToolkit.dll），Python 包依赖 numpy、strenum、MaaAgentBinary；其发现代码会执行 adb connect 等操作，不能假定为纯只读或可直接独立部署。当前不引入原生依赖，优先自有规则与标准协议。独立组件真实 Windows 工件增量、运行耗时、失败隔离和 LGPL 分发条件仍须验证，若要引入需维护者授权。

WP06 默认环境发现不执行全局 reconnect offline/kill-server/start-server；保留显式授权接口，现有输入恢复通道尚未改造。没有匹配游戏时可检查已有模拟器进程的本机监听端口，即使有无关在线设备；最多 16 个候选，超出直接阻止。PID 查询失败或非纯数字输出不能建立游戏身份。连接规则仍缺厂商实例查询、明确端口协议证据、多 ADB 服务隔离和手动配置的端到端验证。不得据此承诺全品牌可用。

### 主流模拟器精确发现候选

Androws 即腾讯应用宝，不重复计为品牌。补应用宝注册表、蓝叠配置文件、MuMuManager 与雷电 list2 候选查询；只使用本机有效监听证据，保留原有兜底。蓝叠 4 进程名、MuMu 旧路径补充；版本级矩阵、夜神/逍遥转发配置、ModAVD、Google Play 开发版、GameLoop 待核实，WSA 与 Google Play 玩家版不承诺。上一提交 mypy 集合/布尔变量类型冲突已修正，最新 CI 待验。

### 扩展环境边界

夜神、逍遥和旧版 MuMu 转发配置解析已纳入候选，仅接受目标 guestport 5555 的 TCP 记录与本机实际监听交叉验证。ModAVD 官方文档说明其使用独立 ADB server（https://modavd.github.io/components/manager），需要先实现显式服务端口隔离，不能混用默认 5037；Google Play 游戏开发者版官方文档给出 6520 和版本化 ADB 目录（https://developer.android.com/games/playgames/pg-emulator），纳入手动配置待验，不盲连固定端口。GameLoop 尚无可靠通用自动发现依据，保留通用入口，不写猜测规则；WSA/Google Play 玩家版不承诺支持。

### 显式连接及运行期恢复候选

新增 AdbConnection（可指定本机服务端口与目标地址），前端检测/启动复检预留同一配置入口，成功复检的 ADB 路径、设备号及包名传递给 Worker，重新检查目标而非自动改选。运行期通道失败仅复查原目标，不重启共享服务。尚需完成高级配置 UI、存档及端到端 Windows 验证；设备号和包名并非跨重启的物理实例证明，不能宣称解决所有多服务冲突。

### 高级连接设置候选

在单行运行环境栏加入模拟器设置入口，手动 ADB 路径、设备地址、独立服务端口可选；保存到本机会话，变更清空原检测准入，复检和子进程共享已确认连接。恢复自动检测可清除配置。新增会话/控制器/Worker 离线测试，真实 UI 与 Windows 服务隔离待验。

### PC 身份及排障工具候选

PC 客户端身份集中声明，现行精确窗口匹配不放宽；Steam 进程名仅作为观察候选。匹配失败区分无相关窗口与身份未验证，保留候选证据。新增错误码优先提示和环境诊断包解析（旧包、结构化包、任务包共用原入口）。Steam 窗口所有权、尺寸、抓帧与输入仍需实际样本。修正上一批 subprocess.run 的 mypy 参数错误，最新完整检查待验。

### 上游持续巡检候选

每周一 UTC 01:20 的只读 GitHub Actions 巡检和独立脚本已入分支，监视四个同行仓库五个文件的 Git blob 身份。变化仅生成待审链接，失败明确失败；不自动执行、合并、修改规则或下发。实际工作流首次运行需默认分支或具备手动入口，定时尚未生效，新增测试及真实网络检查待验。
