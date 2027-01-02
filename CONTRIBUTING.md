# 参与贡献

欢迎提交 Issue 和 Pull Request。全部阅读顺序见[文档索引](docs/README.md)。

接受日常路线、识别和输入修复、桌面与诊断改进。改动应能独立说明、验证和回退。
本项目通过窗口画面和输入进行视觉辅助。贡献范围排除游戏内存读取、客户端或数据包修改、反检测、
绕过游戏安全机制、自动 PvP 功能扩展，以及自动上传运行日志和截图。资源动作按
[路线开发与验收](docs/howto/route_change.md)的业务规则验收，工程护栏见[安全矩阵](docs/SAFETY_MATRIX.md)。

每次开工前须阅读 [多人协作与开发管理规范](docs/howto/development_collaboration.md)，按任务分级查重、认领，并从最新官方主线建立独立分支。本地、远程与 Fork 的实际 Git 步骤以该规范为准。

## 本地开发

在 Windows 64 位上使用统一基线 Python 3.13.14（[版本来源](.python-version)），先 fork 再克隆。仓库目录命名为
`auto_game_unified`。在它的父目录运行 Python 模块和测试。

```powershell
git clone <你的 fork 地址> auto_game_unified
py -3.13 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -c "import sys; from pathlib import Path; assert '.'.join(map(str, sys.version_info[:3])) == Path('auto_game_unified/.python-version').read_text(encoding='utf-8').strip(), sys.version"
if ($LASTEXITCODE -ne 0) { throw 'Python 版本不符，请使用固定版本新建独立环境' }
& $python -m pip install -r auto_game_unified\requirements-dev.txt
& $python auto_game_unified/tools/check.py --install-hook
$env:Path = (Resolve-Path -LiteralPath .\.venv\Scripts).Path + ';' + $env:Path
& $python -m auto_game_unified.main --help
& $python -u -m auto_game_unified.desktop
```

如需开发联调 QQ 通知，在同一启动环境设置 `EPIC7_QQBOT_APP_ID`、`EPIC7_QQBOT_CLIENT_SECRET` 和 `EPIC7_QQBOT_USER_OPENID`。个人 OpenID 来自机器人收到的私聊事件；凭据只存本机。通知失败不改变任务结果。[通知实现](core/qqbot.py)

## 按改动选测试

从仓库父目录执行。调试失败用例时可以指定一个 pytest 节点，几次小改后用选择器检查完整的受影响范围。

```powershell
& $python -m auto_game_unified.tools.check --plan --files games/epic7/pet_adoption.py
& $python -m pytest -q auto_game_unified/tests/test_pet_adoption.py::test_mixed_free_evidence_stops_instead_of_guessing
```

| 时点 | 人工和 Agent 共用的流程 |
| --- | --- |
| 提交 | 钩子执行编译、静态检查和文档复审。需要本地复现时按用例或用 `check --files` 验证。 |
| 推送分支 | 无 PR 时按相对主线的完整差异定向验证。有 PR 时由 PR 接管。草稿也只定向。查看 Actions 中 tests 的摘要、选中范围和结果链接。 |
| 正式送审 | 同步主线，核对候选后开正式 PR，或将草稿转为待审。只有 [F1–F4](docs/decisions/0020-cloud-regression.md) 才启动全量。main 要求的是当前合并内容的 `pytest`。 |
| 送审后发现错误 | 可以继续在本地工作。补推不会自动重启全量。提示需要重送时退回草稿，完成修改再转待审。未知影响先补调用方和选测规则。 |
| 发布 | 选择发布候选检查或推送版本标签，按 F5 核对正式全量。已有相同内容与环境的成功全量时只复用。 |

在仓库根目录用 `git push -u origin HEAD` 送测。在 GitHub 的 Actions → tests 查看当前提交。Agent 可用以下命令查看运行记录并跟踪对应任务。PR 用合并结果执行，查询时使用分支提交。已在运行时直接跟踪，不再开一轮。

```powershell
gh run list --workflow tests.yml --commit (git rev-parse HEAD) --limit 5
gh run watch <运行编号> --exit-status
```

从包父目录对已提交分支预览正式范围，先更新 origin/main。下列命令只列计划。

```powershell
$base = git -C auto_game_unified merge-base origin/main HEAD
& $python -m auto_game_unified.tools.pr_tests --base $base --stage submit --plan
```

手动送测选择 Run workflow 和已推送分支，默认按开发范围。Agent 的同等入口为 `gh workflow run tests.yml --ref <分支>`。发布候选加 `-f release=true`。仅维护者明确要求复测时使用 `-f force_full=true -f reason="复测原因"`。主线日常只做快速检查，发布前仍需验证实际工件。不得把已取消或过期结果视为通过。
提交含需要复审的修改时，按钩子提示在提交消息加入 `Doc-reviewed:` 和实际复审结果。
在仓库根目录可用 `python tools/doc_review.py --staged` 查看清单。
进行文档/注释专项时，在包父目录运行 `python -m auto_game_unified.tools.audit_docs --verbose` 检查当前 Git 索引中的 Markdown 路径和符号候选，以及源码注释/docstring 中的显式仓库路径；逐项核实实际实现、有效决策和证据。机器体检不证明语义正确，不为清零删除历史依据，也不因注释不一致擅改业务。生成页改事实来源后复建。

### 手工全量测试

从仓库父目录运行。每次给 pytest 一个尚未创建的独立临时目录。直接使用系统默认目录时，pytest 可能清理既有运行目录；复用已有的 `--basetemp` 也会在用例准备阶段清理。不要让测试进程删除其他任务的临时产物。

```powershell
$python = '.\.venv\Scripts\python.exe'
$pytestRoot = Join-Path (Get-Location).Path 'auto_game_unified/runtime_logs'
if (-not (Test-Path -LiteralPath $pytestRoot -PathType Container)) {
    New-Item -ItemType Directory -Path $pytestRoot -Force | Out-Null
}
$pytestTemp = Join-Path $pytestRoot "_pytest_full_$([guid]::NewGuid().ToString('N'))"
& $python -m pytest -q --durations=10 --basetemp $pytestTemp auto_game_unified/tests
```

只创建父目录，由 pytest 创建本次目录。临时文件留在 Git 忽略的 `runtime_logs/`。保留完整测试汇总和 Python 的实际退出码。历史日志若只有汇总后的 `cleanup_numbered_dir` 删除拦截，记录为退出清理受阻。用例内的 `FAILED` 或 `ERROR` 分开处理。

本地 `tools/check.py --full` 为单 pytest 进程跑完整个 `auto_game_unified/tests`。GitHub 正式定向和全量回归均使用四台四核 Windows runner 并行，按实际选测范围分片，四组覆盖齐全且无重复才允许通过；小范围用例不足四个时允许明确空片。手工本地定向验证可按文件分片。`360 秒 / 400 MiB` 是本机约定验收环境的工程目标，只在那里判定；其他机器上的功能 CI 只判用例结果，不按这条内存线报错。

本机性能验收使用 `python -m auto_game_unified.tools.check --full`。Windows 门禁按执行 pytest 的进程自报的工作集峰值核对 400 MiB，并单独记录 pytest 墙钟。进程指标、JUnit 和日志可用同一轮临时目录名对应。回放使用 OpenCV 和 ONNX 单线程，真实 OCR 输入和判据沿用现有用例。

## 路线与素材

已有模拟器素材时，先读[模板分类与迁移规范](docs/howto/pc_template_mapping.md)。提交跨端识别改动可直接复用[核对表](docs/howto/pc_template_mapping.md#提交前核对)，写清双端正例、误判反例和动作结果。

业务范围和通过条件见[路线开发与验收](docs/howto/route_change.md)，注册和实现见[新增路线指南](docs/EXTENDING.md)。截图与模板的取材、脱敏和入库压缩见[截图与模板采集](docs/TEMPLATE_CAPTURE.md)。 新增通用路线先核对[模拟器生产素材来源](docs/TEMPLATE_CAPTURE.md#新增通用路线的生产素材)：优先复用共享图，无模拟器真实原图则保留待采并保持草稿，PC 原图只作为兼容和回放证据。跨会话协作优先用独立分支和工作树，共用工作树时按负责人精确暂存。

从仓库父目录用 `python -m auto_game_unified.tools.new_decision` 编号并建立决策草稿。决策与交接的记录位置见[项目治理](GOVERNANCE.md#资料放在哪里)。

## 从提交到合并

从最新 `main` 建主题分支，逐个暂存本次改动，使用 `类型(范围): 一句话` 提交，正文写明原因。推送后开 PR，说明变更、实际验证、证据及尚待复核的范围。合并前通过名为 `pytest` 的必需检查并处理评审意见。职责和发布权限见[项目治理](GOVERNANCE.md)，字段见[PR 模板](.github/PULL_REQUEST_TEMPLATE.md)。

以下为外部 Fork 已按协作规范配置 upstream、工作树干净时的示例；主仓协作者使用 origin/main。

```powershell
git fetch --prune upstream
git switch -c fix/arena-team-page upstream/main
git add -- games/epic7/arena.py
git commit -m "fix(arena): 修复队伍页识别"
git push -u origin HEAD
gh pr create --base main --fill
```

## 打包（改动了打包配置才需要）

在仓库根目录、与打包 CI 一致的独立 Windows x64 Python 环境中运行（解释器版本见
[打包工作流](.github/workflows/package-smoke.yml)）。构建依赖与 CI 共用 `requirements-build.txt`，
无需另行安装或升级 PyInstaller。开发、视觉回归和发行使用同一固定 Python 版本，但各自独立虚拟环境与依赖清单。

```powershell
python -m pip install -r requirements-build.txt
python packaging/build.py
```

它会跑 PyInstaller 目录版打包 → 跑一次
`ArkyAssistant.exe --self-check`（检查运行产物目录可写、游戏模板、适用路线模板装配及 RapidOCR 配置和模型能否初始化；暂停路线跳过）→ 打免安装 ZIP 并写 `SHA256SUMS.txt`（仅本地与 CI 校验用，不作为发行附件）。另有一条 `check_pruned_binaries`
守着 spec 剔掉的 videoio ffmpeg 二进制真没进产物。构建请走 `packaging/build.py`，
它统一了产物目录、自检与 ZIP 文件名的规则。

产物在 `packaging/dist/`（已 gitignore，不进历史）。

`--no-build` 复用已有目录版，只重打 ZIP；`--skip-smoke` 仅供调试，不是发布验收。发布候选须执行完整的冻结版验证（见[发布手册](docs/howto/release.md)）。

**验证冻结版的 worker 交接**（离线，不需要游戏、不发任何输入）：

```powershell
python tools\verify_frozen_worker.py --exe packaging\dist\ArkyAssistant\ArkyAssistant.exe
```

它用桌面端同一条 `WorkerController.start()` 启动产物，子进程跑隐藏参数
`--offline-probe`：只观察停止信号，**不装配路线、不截图、不点击**，即使游戏已经打开
也不会碰它。期望两次结果：到点正常结束（退出码 0）；父进程写 `stop.signal` 后，
子进程读到并退出 130。同时核对只有 `ArkyAssistant.exe` 一个子进程、命令行带
`--worker`、没有窗口、输出能回传父进程。

**默认只出免安装版**。用户解压 ZIP、双击 `ArkyAssistant.exe`
就能跑。想要安装包再加 `--installer`。这一步需要 **Inno Setup 6**，缺少时脚本会跳过。公开发布与回退按[发布手册](docs/howto/release.md)。

四个容易踩的点：

- 打包版的运行产物写在 `%LOCALAPPDATA%\ArkyAssistant`，源码运行仍写在仓库目录 ——
  规则在 `core/data_paths.py`，别在别处再写一份；
- spec 按源码收集项目模块；加载期结论门槛使用运行时标记验证，不依赖 `inspect.getsource`。更改收集方式须重新验证冻结版。RapidOCR 数据和动态子模块必须完整收集，不能只检查 import；
- `installer.iss` 必须是 **UTF-8 带 BOM**，否则 Inno 按 ANSI 读，中文全乱码；
- `packaging/languages/ChineseSimplified.isl` **不要删**。Inno 官方发行版不带简体中文，
  这份是从 issrc 的 `Files/Languages/Unofficial/` 取的第三方翻译，`installer.iss`
  的 `[Languages]` 直接引它。删了脚本编不过。

安装版的行为（改 `installer.iss` 前先确认这几点仍然成立）：

- **按用户安装、不提权**：`PrivilegesRequired=lowest` 时 `{autopf}` 自动展开成
  `%LOCALAPPDATA%\Programs\ArkyAssistant`，全程不弹 UAC，非管理员账户也能装。
  想装到 `Program Files` 得显式传 `/ALLUSERS`；
- **卸载保留用户数据**：`%LOCALAPPDATA%\ArkyAssistant` 下的日志与诊断不删，
  那是用户自己的运行记录；
- 打完包至少走一遍「装 → 跑 `--self-check` → 卸」，别只看 ISCC 返回 0 就当成能用。

## 许可证与协作准则

提交即表示你同意以 [MIT License](LICENSE) 授权你的贡献。
注意：MIT 只覆盖原创代码，**不覆盖游戏画面与从中裁切的模板**，详见 [NOTICE.md](NOTICE.md)。
协作按[行为准则](CODE_OF_CONDUCT.md)进行。
