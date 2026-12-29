---
topic: release
when: 维护者准备 GitHub Release 或复核发布工件时
last_verified: 2026-12-06
review_when: 发布权限、桌面版本来源、打包入口、工件内容或第三方依赖变化
---

# 发布手册

维护者从 `main` 上已通过 PR 检查的提交准备发行，并确认候选版本通过完整回归。GitHub tag 标记代码版本，GitHub Release 提供 ZIP 附件，桌面更新检查读取 Release。[项目治理](../../GOVERNANCE.md)

## 准备版本和内容

1. 更新桌面版本号，核对现状页与用户手册。对照待发布提交与上一个发布标签之间的 Git 记录，在 GitHub Release 草稿汇总用户可见的变化、适用范围和升级须知。首次发布使用 `v<版本>` tag。同一产品版本确需补发时，保留旧 tag，用唯一的 `v<版本>-<日期或构建编号>` 正式发行 tag 指向本次已验证的准确源码；ZIP 文件名和包内产品版本保持原产品号。[版本号](../../desktop/catalog.py) · [现状页](../STATUS.md) · [用户手册](../USER_GUIDE.md)
2. 核对 README、用户手册的下载入口、功能说明和界面截图。使用 `python -m auto_game_unified.tools.capture_release_screenshots --output release-screenshots`（在仓库父目录执行，Windows 环境）从候选源码生成任务中心和运行日志预览；运行日志使用明确标识的演示数据。核对中文文字清晰、版本号正确、控件完整且无私人信息后，替换 `docs/images/` 对应 PNG。截图工件必须人工复核；不能把生成成功或离线截图当作游戏实机通过。
3. 核对待发布提交的完整回归记录。同内容同环境已有通过记录时沿用，缺记录时由 GitHub 发布检查补跑一次。公开前确认标签检查通过并留下本轮或复用的运行链接。[测试与回归规范](../decisions/0020-cloud-regression.md)
4. 按候选版本逐项核对公开支持范围。稳定组合须满足业务验收标准，待验组合写明试用范围和限制，存在安全阻断的组合按业务标准暂停放行。保存脱敏验收汇总和原始证据索引。[路线开发与验收](route_change.md#6-什么时候可以稳定发布) · [路线验收记录](route_acceptance.md)
5. 声明达到共享视觉迁移目标时，在 PR 和发行说明中列出发布范围内的模拟器路线、PC 完整通过数、使用默认策略通过数和已登记的例外。默认策略占比以发布范围内的全部模拟器路线作分母。[共享视觉迁移目标](../decisions/0009-universal-vision-contract.md)
6. 对照实际工件，逐项核对游戏图像、截图、第三方库与外部扩展的授权和分发条件，包括 Fluent Widgets、adbutils 与 MaaFramework。核对 `LICENSE-MaaFramework.md`、原生库和来源链接，运行打包程序自检。人工核对许可文件已随包，以及随包 ICU 库有无与系统同名。本机诊断、个人数据、令牌、Git 元数据和未经核对的外部源码与工件分开。[项目许可](../../LICENSE) · [权利声明](../../NOTICE.md) · [Windows ICU 文档](https://learn.microsoft.com/en-us/windows/win32/intl/international-components-for-unicode--icu-) · [Fluent Widgets 上游许可](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)

## 候选工件生成与验收

启用一键更新后，Windows 免安装包必须同时含独立 `ArkyUpdater.exe` 与 `arky-package.json`。发布前必须验证两个不同产品版本的真实冻结包：旧助手退出、新版自检和界面确认、旧版回滚、数据目录独立并保留、启动未确认时不报成功。源码模拟与单包自检不能替代此项。可在 GitHub Actions 的 `package-smoke` 手动开启 `verify_update_pair`，测试用的高一版 ZIP（携带仅测试用的启动故障注入）只在 runner 临时目录生成，不上传、不发布；用 `updater-frozen-pair.json` 核对结果。以 release/ 分支提交候选 PR 时，云端尝试从当前 GitHub 正式发行下载旧版并核验发行资产摘要，验证正式旧包到候选 ZIP 的升级；失败回退使用另行构建的故障注入包，不上传、不发布。候选包未公开时，普通用户的「检查更新」仍不会发现它。版本检查仅提示高于当前的产品版本，同版重打需要手动下载；工件源码身份仍须与发行标签一致。

升级验收使用用户实际持有的旧包，记录版本、构建及分发形式。免安装版解压到新目录，安装版沿用原账户和安装目录，分别核对设置保留、中文路径启动、环境复检、安全停止、正常退出和回退。未取得对应旧包时标为待验。开发分支的离线结果不能替代候选包验收。

逐项记录实际验证的模拟器品牌、完整版本、游戏渠道和入口。抽查原先检测失败的环境，分别记录自动发现、连接助手恢复、任务启动复检与进入目标页的结果。发布说明只列已验证的组合，并明确仍在试用或待验的范围。

云端可由[打包工作流](../../.github/workflows/package-smoke.yml)在 Windows x64 上生成候选 ZIP，并在解压验证通过后保留工件。发行标签触发的工件须与目标 tag 的提交、版本和验收 manifest 一致；PR 工件只用于候选验证，不能直接当作正式发行附件。工作流不自动公开 Release。也可在与工作流一致的独立 Windows x64 Python 环境安装 `requirements-build.txt`，按贡献指南生成免安装版，按需加做安装版。记下构建提交、Python、PyInstaller 和实际解析的依赖版本。运行依赖仍含版本范围与间接依赖，不把构建工具的精确版本声明当作完整依赖锁。[打包命令与安装版](../../CONTRIBUTING.md#打包改动了打包配置才需要)

执行 `python packaging/verify_release.py`，将候选 ZIP 解压到中文安装目录，运行无窗口自检（含 Qt 运行库、路线模板与 RapidOCR 初始化），验证 worker 正常退出和停止信号。OCR 初始化通过只证明资源可加载，并非真实识别准确性已验收；变更 OCR 时另用固定正反例验证识别。核对顶层目录并从中文安装目录实际启动桌面界面；在无本机 Python 环境的隔离 Windows 条件下确认候选 EXE 可运行。用候选工件验证本次变更影响的桌面入口和目标路线，按业务标准复用未受影响范围的已有证据。发布附件来自同一次验收的产物。GitHub 会为发行附件生成 SHA256 摘要，发布前用构建打印的哈希核对一致即可，无需另外上传校验文件。[实机验证](live_verification.md)

工作区的运行只覆盖记录中能辨认的入口、设置与业务结果。候选放行时把游戏及客户端版本、输入通道、助手修订和工件校验值一并关联到验收记录。未知项继续待核。[台账适用范围及现有证据](route_acceptance.md#1-台账按适用范围填写)

构建脚本在 PyInstaller 前后检查源码提交及工作树状态，在 EXE 同目录生成 `build_identity.json`（唯一构建标识、产品版本、UTC 时间、源码提交及状态、EXE SHA256）。洁净状态只代表两次观测一致，不能代替独立干净构建和发行工件核验。重打包保留原有身份，身份与 EXE 或版本不一致时必须重新构建；缺少身份的旧工件不得通过发行验证。验证器从实际解压工件读取身份并关联 ZIP 校验值，写入验收 manifest。关于、环境日志及诊断包引用同一构建身份，缺失或不匹配时显示未知。

## 发布和回退

维护者在 GitHub 创建 Release 草稿，关联 `main` 的目标提交和对应 tag，只上传一个 Windows x64 免安装 ZIP，文件名为 `ArkyAssistant-v<版本>-win-x64.zip`。PC 客户端与安卓模拟器共用。发行说明写明解压后运行 `ArkyAssistant.exe`，README 的「快速下载」须能到达当前正式发行附件。公开前核对附件大小和 GitHub 生成的 SHA256 摘要。

新版发布后，验证 README 的下载入口及应用内更新所用的 GitHub 最新正式发行入口均能到达新版，再清理本地旧包、历史 Release 中的旧包附件及其校验文件。保留历史 Release、标签和 GitHub 自动生成的源代码归档。旧包附件移除后，其直链失效。

发现回归时，在 Release 说明标注受影响范围。用小范围 PR 修复或回退后发布新的修订版本。
涉及隐私或资源误操作时，先按安全政策处理，保留只供维护者审阅的现场证据。[安全政策](../../SECURITY.md)
