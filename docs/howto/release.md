---
topic: release
when: 维护者准备 GitHub Release 或复核发布工件时
last_verified: 2026-12-06
review_when: 发布权限、桌面版本来源、打包入口、工件内容或第三方依赖变化
---

# 发布手册

维护者从 `main` 上已通过 PR 检查的提交准备发行，并确认候选版本通过完整回归。GitHub tag 标记代码版本，GitHub Release 提供 ZIP 附件，桌面更新检查读取 Release。[项目治理](../../GOVERNANCE.md)

## 准备版本和内容

1. 更新桌面版本号，核对现状页与用户手册。对照待发布提交与上一个发布标签之间的 Git 记录，在 GitHub Release 草稿汇总用户可见的变化、适用范围和升级须知。每个公开版本使用唯一的 `v<版本>` tag，首次发布以候选提交的实际功能和限制为准。[版本号](../../desktop/catalog.py) · [现状页](../STATUS.md) · [用户手册](../USER_GUIDE.md)
2. 核对待发布提交的完整回归记录。同内容同环境已有通过记录时沿用，缺记录时由 GitHub 发布检查补跑一次。公开前确认标签检查通过并留下本轮或复用的运行链接。[测试与回归规范](../decisions/0016-test-regression-policy.md)
3. 按候选版本逐项核对公开支持范围。稳定组合须满足业务验收标准，待验组合写明试用范围和限制，存在安全阻断的组合按业务标准暂停放行。保存脱敏验收汇总和原始证据索引。[路线开发与验收](route_change.md#6-什么时候可以稳定发布) · [路线验收记录](route_acceptance.md)
4. 声明达到共享视觉迁移目标时，在 PR 和发行说明中列出发布范围内的模拟器路线、PC 完整通过数、使用默认策略通过数和已登记的例外。默认策略占比以发布范围内的全部模拟器路线作分母。[共享视觉迁移目标](../decisions/0009-universal-vision-contract.md)
5. 对照实际工件，逐项核对游戏图像、截图、第三方库与外部扩展的授权和分发条件，包括 Fluent Widgets。人工核对许可文件已随包，以及随包 ICU 库有无与系统同名。本机诊断、个人数据、令牌、Git 元数据和未经核对的外部源码与工件分开。[项目许可](../../LICENSE) · [权利声明](../../NOTICE.md) · [Windows ICU 文档](https://learn.microsoft.com/en-us/windows/win32/intl/international-components-for-unicode--icu-) · [Fluent Widgets 上游许可](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)

## 本地生成与验收

在与[打包工作流](../../.github/workflows/package-smoke.yml)一致的独立 Windows x64 Python 环境安装 `requirements-build.txt`，按贡献指南生成免安装版，按需加做安装版。记下构建提交、Python、PyInstaller 和实际解析的依赖版本。运行依赖仍含版本范围与间接依赖，不把构建工具的精确版本声明当作完整依赖锁。[打包命令与安装版](../../CONTRIBUTING.md#打包改动了打包配置才需要)

执行 `python packaging/verify_release.py`，将候选 ZIP 解压到中文安装目录，运行无窗口自检（含 Qt 运行库、路线模板与 RapidOCR 初始化），验证 worker 正常退出和停止信号。OCR 初始化通过只证明资源可加载，并非真实识别准确性已验收；变更 OCR 时另用固定正反例验证识别。核对顶层目录并从中文安装目录实际启动桌面界面；在无本机 Python 环境的隔离 Windows 条件下确认候选 EXE 可运行。用候选工件验证本次变更影响的桌面入口和目标路线，按业务标准复用未受影响范围的已有证据。发布附件来自同一次验收的产物。GitHub 会为发行附件生成 SHA256 摘要，发布前用构建打印的哈希核对一致即可，无需另外上传校验文件。[实机验证](live_verification.md)

工作区的运行只覆盖记录中能辨认的入口、设置与业务结果。候选放行时把游戏及客户端版本、输入通道、助手修订和工件校验值一并关联到验收记录。未知项继续待核。[台账适用范围及现有证据](route_acceptance.md#1-台账按适用范围填写)

构建脚本在 PyInstaller 前后检查源码提交及工作树状态，在 EXE 同目录生成 `build_identity.json`（唯一构建标识、产品版本、UTC 时间、源码提交及状态、EXE SHA256）。洁净状态只代表两次观测一致，不能代替独立干净构建和发行工件核验。重打包保留原有身份，身份与 EXE 或版本不一致时必须重新构建；缺少身份的旧工件不得通过发行验证。验证器从实际解压工件读取身份并关联 ZIP 校验值，写入验收 manifest。关于、环境日志及诊断包引用同一构建身份，缺失或不匹配时显示未知。

## 发布和回退

维护者在 GitHub 创建 Release 草稿，关联 `main` 的目标提交和对应 tag，只上传一个 Windows x64 免安装 ZIP，文件名为 `ArkyAssistant-v<版本>-win-x64.zip`。PC 客户端与安卓模拟器共用。发行说明写明解压后运行 `ArkyAssistant.exe`，README 的「快速下载」同步直连该附件。公开前核对附件大小和 GitHub 生成的 SHA256 摘要。

新版发布后，验证 README 的直链及应用内更新所用的 GitHub 最新正式发行入口均能到达新版，再清理本地旧包、历史 Release 中的旧包附件及其校验文件。保留历史 Release、标签和 GitHub 自动生成的源代码归档。旧包附件移除后，其直链失效。

发现回归时，在 Release 说明标注受影响范围。用小范围 PR 修复或回退后发布新的修订版本。
涉及隐私或资源误操作时，先按安全政策处理，保留只供维护者审阅的现场证据。[安全政策](../../SECURITY.md)
