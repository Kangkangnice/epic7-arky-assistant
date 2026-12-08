# 参与贡献

欢迎提交 Issue 和 Pull Request。全部阅读顺序见[文档索引](docs/README.md)。

接受日常路线、识别和输入修复、桌面与诊断改进。改动应能独立说明、验证和回退。
本项目通过窗口画面和输入进行视觉辅助。贡献范围排除游戏内存读取、客户端或数据包修改、反检测、
绕过游戏安全机制、自动 PvP 功能扩展，以及自动上传运行日志和截图。资源动作按
[路线开发与验收](docs/howto/route_change.md)的业务规则验收，工程护栏见[安全矩阵](docs/SAFETY_MATRIX.md)。

## 本地开发

在 Windows 64 位上使用 CI 基线 Python 3.11，先 fork 再克隆。仓库目录命名为
`auto_game_unified`。在它的父目录运行 Python 模块和测试。

```powershell
git clone <你的 fork 地址> auto_game_unified
py -3.11 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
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

| 时机或影响 | 执行范围 |
| --- | --- |
| 开发中改一个判据或修一个错误 | 先跑失败用例及最相似反例。需要整条路线反馈时用 `check --files <路径>`。 |
| 本地提交 | 钩子运行静态检查和暂存文件对应的测试。宠物领养逻辑查路线、注册和安全约束；宠物屋标题素材还会查导航。 |
| 普通分支 push | CI 核对编译、静态、治理和图鉴。可在分支上迭代，到准备评审时开 PR。 |
| 只改项目 Markdown、已登记的展示图、英雄头像或分类、已登记的宠物／企鹅／装备回放 PNG 或相应测试的 PR | 在合并结果上运行治理门禁及所有受影响的测试。转场、接力和界面文案等规范另有对应契约测试。 |
| 只改已核验的独立行为及其回放 | 首个试点是主线补星选卡模块 `games/epic7/story_star_cards.py`、`tests/test_story_star.py` 和 `tests/fixtures/epic7_story_star_pc/` 的直接 PNG。可与文档同改。本地与 PR 都检查补星回放、注册、桌面预检、接力、转场、安全停止和源码边界。 |
| 含补星主循环、其他未登记的运行代码、生产页面模板、共享夹具、依赖、打包、CI 或其他未登记路径的 PR | 在合并结果上运行完整离线套件。多种改动取较严的一档；连续推送取消同一 PR 旧版本的检查。 |
| 发布候选、版本标签、维护者手动触发 | 有可核验的同内容同环境全量通过记录时复用，否则补跑一次。按[测试与回归规范](docs/decisions/0016-test-regression-policy.md)判断何时重跑。 |

本地预览用 `--plan --files <仓库相对路径>`。已提交的改动可用 `--plan --since origin/main`。
新增未跟踪的文件需显式列出或暂存。暂存区为空时默认读取整个已跟踪工作区，多任务并行时优先显式指定路径。
本地检查默认定向，未映射或共享路径只提示、不会自动全量；按风险补跑相应测试，未登记或共享运行改动的 PR 由选择器执行全量。存在应跑的测试但无 pytest 解释器时拒绝提交，不把编译检查当作通过。维护者扩大定向范围前应核对直接消费者、
跨路线契约及反例，并给分层选择增加回归测试。具体放行条件见[测试与回归规范](docs/decisions/0016-test-regression-policy.md)。路线按行为变化提交目标客户端实机闭环和风险回放。
提交含需要复审的修改时，按钩子提示在提交消息加入 `Doc-reviewed:` 和实际复审结果。
在仓库根目录可用 `python tools/doc_review.py --staged` 查看清单。

### 手工全量测试

从仓库父目录运行。每次给 pytest 一个尚未创建的临时目录。直接使用系统默认目录时，pytest 会在退出时清理以前的运行目录，可能触发 WorkBuddy 的 `safe-delete` 批量删除保护。复用已有的 `--basetemp` 也会触发清理，只是发生在用例准备阶段。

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

全量在 `tools/check.py --full`、手动命令和 CI 里都是**一个 pytest 进程**跑完整个 `auto_game_unified/tests`：不按文件分片、不并行。本地提交与 PR 的定向检查仍会按文件分片，那是另一条路。`360 秒 / 400 MiB` 是本机约定验收环境的工程目标，只在那里判定；其他机器上的功能 CI 只判用例结果，不按这条内存线报错。

本机性能验收使用 `python -m auto_game_unified.tools.check --full`。Windows 门禁按执行 pytest 的进程自报的工作集峰值核对 400 MiB，并单独记录 pytest 墙钟。进程指标、JUnit 和日志可用同一轮临时目录名对应。回放使用 OpenCV 和 ONNX 单线程，真实 OCR 输入和判据沿用现有用例。

### 分层测试契约（迁移试点）

测试先声明覆盖义务，再选择最小真实输入；不因平台数量增加而复制所有业务测试。L0 直接测公共决策；L1 用真实图验证判据及反例；L2 在已验证的类型化证据边界执行真实业务状态机或 Runner，禁止替换业务决策、回执或安全停止；L3 保留代表性真实序列及完整 Runtime 入口、输入、收尾；L4 验证真实平台差异与适配。L0–L4 都属于完整离线回归，实机验收另计。

试点企鹅购买使用 `tests/route_evidence.py`，每项本路线测试职责登记于 `tests/route_test_layers.json`，由静态门禁检查登记完整性。L2 只消费明确的同端真实原子测量，未知原子请求失败；不能将其作为视觉正确性的证据。L1 的局部图必须保留完整声明 ROI、原始参考画布及原点；同一真实帧对照全屏和局部读取，判定、拒绝理由、位置及匹配口径相同。现阶段只接受原始参考尺寸、单模板声明；其他几何、跨区页面证据、组合候选及全屏守卫仍用全图。未完成等价验证的素材不得删除。真实正负样本、历史故障、完整闭环和平台差异仍须独立验证。

全仓路线登记以 `MODE_SPECS` 为准；未审核路线保持 unreviewed，不凭命名自动分层。CI 全量产物中的 `collection.json` 保存真实 pytest 节点与参数化身份，`test-inventory.json` 关联已审核职责、未审核节点及截图候选消费者；原 JUnit 提供逐例耗时和结果。登记是覆盖职责索引，不替代独立证据或真实回归。动态引用与未命中静态引用都必须审查，不据此删除图片。

## 路线与素材

业务范围和通过条件见[路线开发与验收](docs/howto/route_change.md)，注册和实现见[新增路线指南](docs/EXTENDING.md)。截图与模板的取材、脱敏和入库压缩见[截图与模板采集](docs/TEMPLATE_CAPTURE.md)。跨会话协作优先用独立分支和工作树，共用工作树时按负责人精确暂存。

从仓库父目录用 `python -m auto_game_unified.tools.new_decision` 编号并建立决策草稿。决策与交接的记录位置见[项目治理](GOVERNANCE.md#资料放在哪里)。

## 从提交到合并

从最新 `main` 建主题分支，逐个暂存本次改动，使用 `类型(范围): 一句话` 提交，正文写明原因。推送后开 PR，说明变更、实际验证、证据及尚待复核的范围。合并前通过名为 `pytest` 的必需检查并处理评审意见。职责和发布权限见[项目治理](GOVERNANCE.md)，字段见[PR 模板](.github/PULL_REQUEST_TEMPLATE.md)。

```powershell
git switch -c fix/arena-team-page
git add -- games/epic7/arena.py
git commit -m "fix(arena): 修复队伍页识别"
git push -u origin HEAD
gh pr create --base main --fill
```

## 打包（改动了打包配置才需要）

在仓库根目录、与打包 CI 一致的独立 Windows x64 Python 环境中运行（解释器版本见
[打包工作流](.github/workflows/package-smoke.yml)）。构建依赖与 CI 共用 `requirements-build.txt`，
无需另行安装或升级 PyInstaller。常规开发测试使用前文的 Python 3.11 环境。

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
- spec 当前按源码收集项目模块，加载期结论门槛已改用运行时标记，不再依赖 `inspect.getsource`；更改收集方式仍须重新验证冻结版。RapidOCR 数据和动态子模块必须完整收集，不能只检查 import；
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
