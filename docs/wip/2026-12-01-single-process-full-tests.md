---
route: 单进程全量测试提速与降内存
status: in-progress
owner: Codex 方案交接，接手 Agent 执行
started: 2026-12-01
next_step: 任务 1～3 已落地；任务 4 做了两项（每用例交还工作集、同一回放内复用录制帧），峰值 1159 -> 449~476 MiB、耗时 737~805 秒。时间侧的微优化已实测到头（指纹缓存 ≤1%、OpenCV 线程 ≤3%、OCR 缓存 0%、守卫结论缓存被 39 条用例否掉），详见「任务 4 的时间侧排查记录」。再往 360 秒走只有三条需要拍板的路：合并两个世界首领回放（≈25 秒）、回放内跳过弹窗守卫（≈50~60 秒，改识别契约）、或把目标改成阶段性 600 秒。
---

# 单进程全量测试优化执行方案

## 一、目标和验收口径

Windows 本机内存紧张。项目的全量入口默认只启动 **一次 pytest，使用一个持续的测试进程执行完整套件**。不使用 xdist，不按文件并行，也不把多次串行重启 pytest 算作同一个单进程。现有测试为验证 CLI、Git 或打包而启动的辅助进程可以保留，记录其资源占用。

**最终验收要求同一轮同时满足全量测试通过、墙钟耗时 ≤360 秒、pytest 工作集峰值 ≤400 MiB（419,430,400 字节）。** 先保障内存。阶段参考线为 600 秒与 450 MiB，阶段结果单独汇报。

| 指标 | 测量方法 |
| --- | --- |
| 全量范围 | 采集 `auto_game_unified/tests` 目录的实际 pytest 节点。比较变更前后的节点清单、跳过原因和已知覆盖。分支或参数化节点合并时，逐条说明旧断言的新位置。 |
| 耗时 | 从启动 pytest 到退出的墙钟时间，包含收集、导入、用例和退出清理。编译和静态检查的总耗时另记。 |
| 主内存 | 实际运行 pytest 的 Python 进程在 Windows 上的 `peak_wset`，按字节换算为 MiB。虚拟环境的启动器 PID 和 pytest 执行 PID 可能不同。 |
| 机器负担 | 同时记录调度器及其进程树在同一采样时刻的 RSS 合计、系统最低可用物理内存、页交换或明显系统竞争。进程树合计便于判断本机体验，历史峰值求和不能当成同时占用。 |
| 可复验 | 同一最终提交、同一本机 `.venv`、同一入口、独立的新临时目录复测两轮。保存配置、退出码、收集清单、耗时、峰值和慢项。两轮分别过线，报告实际值。 |

当前约定的 400 MB 沿用历史实测的 **400 MiB** 口径。6 分钟和 400 MiB 是工程目标。性能结论以完整运行的记录为准。

## 二、起点和已证实的问题

项目工作目录在 `D:/AI/codex/auto_game/auto_game_unified`。本地命令从父目录执行，解释器通常为父目录的 `.venv/Scripts/python.exe`。审计使用的主分支基点是 `518f635`，其工作区另有 PC 迁移修改。接手时查看 `git status --short --branch`，按仓库规范在独立工作树处理，保留其他会话的改动。基准说明需写出使用了哪个提交和哪些工作区改动。

| 证据 | 已确认的结论 |
| --- | --- |
| 11 月 26 日同一 `.venv`、161 个文件 | 单进程 374.23 秒、610.4 MiB，3435 通过、1 跳过。264.20 秒与 399.4 MiB 来自最多两路的 19 批校准实验。流式回放与 OCR 修订见 `394d20e`、`cca9e49`。 |
| 12 月 1 日完整单进程日志 | 1715.65 秒，3924 通过、5 跳过。约 1.1 GiB 来自当时 `tools/check.py` 的峰值记录。四个共享回放文件耗时约 1089 秒，旧日志里其余用例仍约 626 秒。 |
| 世界首领同一用例的三组对照 | 真实等待 91.17 秒。仅 Runner 链使用虚拟等待 17.29 秒。导航、回大厅和 Runner 链都虚拟化后 7.11 秒。三个对照都通过。 |
| 支线倒计时整文件对照 | 32 项通过。只在三个落盘用例里把账号读取替换成空结果后，峰值从 831.4 降至 242.6 MiB。真实倒计时 OCR 测试仍执行。 |
| 桌面 v65 | 历史整文件最高 586 秒。全局主题设一次、窗口处理延迟销毁后，现有夹具定向复测 35 项通过，25.51 秒。 |

本机原始证据在 `D:/Cache/Temp/auto-game-full-perf-20261125/` 的 `continued-final-venv.json` 和 `calibrated-results.json`，以及 `D:/Cache/Temp/auto-game-test-audit-20261201-0f0e26fd/` 的 `legacy.json`、`worktree.json`、`virtual.json`、`countdown-timings.memory.json` 和 `countdown-no-account-ocr.json`。12 月 1 日全量原日志为仓库 `runtime_logs/_profile_full_20261201_185237.log`。这些路径是辅助证据，执行和验收以接手后重新记录的基线为准。

## 三、执行顺序

### 0. 建立基线和采样

- [x] 确认 Python、pytest、OpenCV、RapidOCR、ONNX Runtime、PySide6 版本，以及启动时的可用内存。用相同解释器做前后对照，记录是否有别的全量测试同时运行。
- [x] 从仓库父目录采集节点，再用下面的直接命令跑一次基线。使用 JUnit 保存节点和耗时。对待验分支本身已有的失败，先记录具体节点和原因，再把功能失败与性能变化分开分析。
- [x] 使用现有 `tools/check.py` 的进程采样或仓库 `tools/test_timing/_legacy_codex/suite-architecture.py` 的 pytest 内部采样作参考。在诊断运行中可以记录每个用例结束时的 RSS 和累计峰值，以定位首次越线用例。用已知分配小实验校验采样选的是执行进程，正式验证再用任务 1 的统一入口。环境注入导致 Git 测试失败时，记录复现条件，勿放宽功能门禁。

```powershell
Set-Location -LiteralPath 'D:/AI/codex/auto_game'
$python = (Resolve-Path -LiteralPath '.venv/Scripts/python.exe').Path
$auditDir = Join-Path ([IO.Path]::GetTempPath()) ("epic7-single-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $auditDir | Out-Null
& $python -m pytest --collect-only -q -p no:cacheprovider auto_game_unified/tests |
    Set-Content -LiteralPath (Join-Path $auditDir 'collected.txt') -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw '全量节点收集失败' }
$base = Join-Path $auditDir 'pytest'
$junit = Join-Path $auditDir 'junit.xml'
& $python -m pytest -q -p no:cacheprovider --durations=50 "--basetemp=$base" "--junitxml=$junit" auto_game_unified/tests
$pytestExit = $LASTEXITCODE
Write-Output "pytest exit code = $pytestExit"
```

若在独立工作树执行，使用该工作树的父目录，保持检出子目录名 `auto_game_unified`。上述命令本身输出 pytest 耗时。峰值和完整墙钟由监测记录补齐。

### 1. 锁定默认全量入口

**涉及文件**　`tools/check.py`、`tests/test_check_gate.py`、`CONTRIBUTING.md`。核对 `tools/pr_tests.py` 和 `.github/workflows/tests.yml` 的全量路径，它们目前已直接调用一次 pytest，按实际差异决定是否需要改动。

- [x] 先增加失败用例。模拟两个以上测试文件，设置 `EPIC7_CHECK_WORKERS=4`，调用全量入口，断言只启动一次 pytest、目标是整个 `auto_game_unified/tests`，并断言 `_run_parallel` 未调用。另测选型结果覆盖全部测试文件的路径也会采用单进程。用 stub 接住进程启动，定向测试无需真的跑一轮全量。
- [x] 通过 `main()` 把全量语义传给 `run_tests()`，例如增加仅关键字参数 `full: bool = False`，覆盖 `args.full or targets == all_targets`。全量分支先确定完整目录为唯一目标，再复用单次启动、独立日志和 JUnit 路径。显式的全量分支跳过 `choose_workers` 和 `_run_parallel`。现有定向检查的行为可沿用。保留 `--plan` 纯预览，以及 pytest 测试辅助进程的正常行为。
- [x] 核对文档、发布标签、手动和定时 CI、以及 PR 回退全量的入口。若保留现有直接调用，给回归补上一次启动和完整目录参数检查。维持 CI 必需检查名 `pytest` 及现有全量触发条件。
- [x] 采样、功能退出码和性能验收采用独立结果。现有 `_judge` 会把非零退出码加上「N passed」当成清理误报。性能失败只在 pytest 结果归类后单独判定。用测试验证 pytest 全绿但峰值超线时，性能验收仍失败。若装置缺失或未采到峰值，如实记录为未采到。
- [x] 跑 `tests/test_check_gate.py`。普通使用说明写明全量默认一个 pytest 进程，阶段性的本机性能门槛只针对约定验收环境，避免给不同机器的普通功能 CI 增加误报。

### 2. 先降内存，移除落盘用例的意外账号 OCR

**涉及文件**　`tests/test_epic7_side_story_countdown.py`。账号读取入口在 `main.py::inspect_side_story_countdown`，OCR 实现在 `games/epic7/account_profile.py`。

- [x] 检查 `_inspect_with_payload` 是否已由其他会话补上账号边界。在三条落盘用例共用的 helper 内沿现有 patch 写法增加 `monkeypatch.setattr(main_module, "read_account", lambda _screen: None)`。该 helper 已替换探针与 `run_mode`，落盘场景走默认账号作用域，继续检查分钟、小时、失败时旧账本原样保留。
- [x] 整文件复跑 `tests/test_epic7_side_story_countdown.py`，确认真实 OCR 小时、分钟、读不到时的反例仍通过。用独立 pytest 进程对比峰值。历史 243 MiB 是该文件对照参考值，保留接手时实际测得的结果。
- [x] 核对竞技场积分与支线 OCR 仍使用 `RapidOCR(det_limit_type="max", det_model_path=None)` 及已限制作用域的测试夹具。若全量仍在账号识别处冲峰，先追到具体用例和模型再处理。真实账号 OCR 留在专门的验证边界，生产识别参数须有真实输入的正确性证据才改。

### 3. 去掉共享回放里的真实等待

**涉及文件**　`main.py` 的运行装配、`tests/test_shared_pc_business_replay.py`、`tests/test_shared_pc_remaining_routes.py`、`tests/test_shared_pc_scenarios.py`、`tests/test_shared_pc_daily_combo.py`。已有接口包括 `Runtime(monotonic=...)`、`run_mode(sleep=...)` 和 `Epic7Navigator(..., sleep=...)`。先确认手头提交是否已包含后两个装配点。

- [x] 用 `test_shared_pc_remaining_routes.py::test_world_boss_default_two_battle_receipts[emulator]` 先做定位。在回放内为允许调用的虚拟等待记录次数和时长，用诊断 spy 定位任何漏入的真实等待。回归断言针对依赖是否透传和真实等待是否为零。耗时秒数单独记录，避免将机器波动写进普通单元测试失败条件。
- [x] 优先从 `run_mode()` 创建 `Epic7Navigator` 的位置传入同一个回放 `sleep`。导航器已有 `self.sleep`，`return_home()` 已将它传给 `return_home_v2()`。按这条链实测导航转场和 ESC 收尾。生产装配保留默认等待，在 fake runtime 中按原记录的帧节奏推进虚拟时钟。
- [x] 检查 `_run_daily()` 的路线回放、`build_probe`、段间回大厅和结束巡检。已有 `sleep` 透传覆盖路线 Runner。若诊断仍在段间或巡检观测到真实等待，再沿 `_build_daily_probe_reading_account` 和 `_build_daily_probe` 的现有构造路径透传，避免把可选参数无条件传给现有替身。共享回放可用只适用于该组测试的等待断言，避免全局把 `time.sleep` 替换成空函数。
- [x] 核对战斗监督、重试和超时读取同一回放时钟。重复截图和慢转场按原步进执行。断言点击顺序、坐标、扣费边界、完成次数、回执、回大厅、未知和人工停止。保留真实截图、决策器、Runner、监督器和守卫。
- [x] 先跑世界首领双方，再跑共享回放四文件、`tests/test_navigation.py`、`tests/test_home_return_failure.py`、`tests/test_battle_supervisor.py`、`tests/test_daily_tasks.py`。报告四文件总耗时与剩余真实等待位置。历史世界首领单例约 7 秒为定位参考。

### 4. 压缩剩余视觉开销和长进程常驻量

先用任务 0 的测量方式重跑整套，按每文件累计耗时和峰值首次跳升定位。优先处理能解释差额的热点，一次只改一类。下面的操作以实际测量为启用条件。

| 若证据指向 | 最小候选改动与验收 |
| --- | --- |
| 解码、RGB 拷贝和同时持有大量帧 | 在同一回放中复用连续不变的录制帧，沿用 `tests/fixture_images.py` 的 `iter_named_frames()` 和缓存字节预算。模拟录制中变化的帧必须继续产出；用于改图、偏色、遮挡的帧仍要有独立数组。对齐解码次数、每帧内容与动作序列。 |
| 同一截图被多轮用于测试不同断言 | 每个真实回放轨迹共用一次执行结果，同时检查坐标、状态、次数和转场。纯规则分支用已验证的结构化观察值测试。查验两个世界首领回放的断言集合是否有重叠，能合并的前提是原入口、回大厅、每场回执和编队配置等不同证据都有明确去处。端到端保留双后端真实接线。 |
| 模板或匹配结果缓存跨文件增长 | 分别测图像缓存、模板缓存、匹配结果缓存的占用和命中收益。用现行 `EPIC7_TEST_FIXTURE_CACHE`、`EPIC7_MATCH_CACHE` 做单变量短测。优先调整测试缓存持有时间或字节预算，缓存变化需保持可变数组副本、不同后端及内容校验，避免用数组 ID 单独作跨帧键。 |
| OpenCV 或 ONNX 原生工作集冲高 | 用最小单例和整文件两种方式复现。确认是输入放大、模型留存，还是匹配工作区。验证真正的模型尺寸与帧级识别结果，避免以裁剪、降阈值或缩小搜索范围直接换掉历史识别契约。 |
| 桌面控件和跨模块资源 | 沿用 `tests/test_v65_desktop_window.py` 现有主题一次、窗口销毁与 DeferredDelete 处理。若图表显示控件或会话越积越多，先核对关闭和销毁确实发生，以及其他模块是否创建额外 QApplication 或模型。 |
| 大目录扫描或嵌套收集 | 以 `tests/test_anchor_ledger.py`、`tests/test_route_acceptance.py` 为候选。用小临时目录验证排序、尺寸过滤、边界和失败路径，同时保留真实收集或真实目录集成样本。能由同一次执行得到的断言可共用结果。 |

旧记录扣除四个共享回放文件后仍约 626 秒，所以任务 3 完成只是一个检查点。首轮排查可先按四个共享回放文件合计 90 秒、其余用例 245 秒、收集与结束 25 秒划分 360 秒预算。这是排查分工用的初始分配，按新基线重分，总目标保持 360 秒。每做一次改动，都记录新基线距离 **360 秒和 400 MiB** 各差多少。剩余时间按文件定位，剩余峰值按第一个跳升的用例复现。

**本行已按证据执行的两项（2026-12-02）**

1. *长进程常驻量*（表里没单列，但它解释了 1000 MiB 里的大部分）：实测 RSS 前 138 条用例就从 77 MB 爬到 351 MB，而三个已知缓存合计只有约 50 MB ⇒ 是「已释放页留在工作集」。`tests/conftest.py` 每用例收尾 `EmptyWorkingSet`，9 文件对照 417 → 169 MiB、40.17 → 31.90 秒。全量峰值 1027 → 475 MB。可用 `EPIC7_TEST_TRIM_WS=0` 关。
2. *「解码、RGB 拷贝和同时持有大量帧」这一行*：同一用例里同一张录制帧被解码两三份（`_world_boss_battle()` 调两次、`_closeout()` 再取一次大厅页）。两个回放的 `_frame()` 加按用例清空的缓存后，business_replay 峰值 → 260.8 MiB、remaining_routes → 275.0 MiB，断言全过。

还**没有**做的三行：①「同一截图被多轮用于测试不同断言」——两个世界首领回放的断言集合尚未合并；②「OpenCV 或 ONNX 原生工作集」——没做最小单例复现，剩余 60～76 MiB 峰值大概率在这里或某条尚未定位的用例；③「桌面控件」与「大目录扫描」——`test_anchor_ledger.py::test_frame_pool_is_sorted_and_ratio_filtered` 单条仍要 19～24 秒，`frame_pool()` 只在一条用例里调用一次，缓存无从共享。

**时间侧排查记录（2026-12-02，结论：微优化已到头）**

先量，再改。两处有代表性的剖析（cProfile，单文件）：

- `test_navigation.py`（41.4 秒 / 118 条）：`matchTemplate` **14.3 秒**（2831 次 × 5.0 ms）、PNG 解码 **9.7 秒**（291 次 × 33 ms）、取指纹 **6.1 秒**（84948 次 `hashlib.update`，整屏一次 3.5 ms）、`cvtColor` 1.2 秒。三样加起来 30 秒 / 41 秒。
- 世界首领回放单条（8 秒）：OCR 占 **40%**（11 次识别 × 0.56 秒），匹配占 40%。但**不能外推**：八个大文件合计 322 秒，其中 OCR 只有 21 秒（6.5%）。

试过、实测无效或有害，因此**没有留下**的四项：

1. **同一帧指纹按对象缓存**（weakref 反查 id，避免整屏重复 sha256）。A/B 两轮：开 85.78 / 84.26 秒，关 86.72 / 84.32 秒 ⇒ 差 ≤1%，不值得为它加一层缓存，已撤回。
2. **弹窗守卫「这一帧没有弹窗」结论缓存**。39 条用例直接红：同一帧重复问时守卫的语义是**每次都重新判**（`test_battle_confirm_submission_survives_a_plain_frame` 一类正是拿跨帧重复来验证状态），已撤回。这条是本轮最有诱惑力也最快被否掉的方案。
3. **OpenCV 线程数** 1 / 2 / 4 = 85.10 / 85.38 / 82.46 秒：4 线程只有 3%，多任务机器上更不稳，不做。
4. **OCR 结果缓存扩容**（48 条 → 2048 条、按摘要做键）：八个文件 OCR 总共 21 秒且重复率低，实测无收益，已撤回。

**因此 360 秒不是「再找几处浪费」能到的**：735 秒 ÷ 3808 条 ≈ 0.19 秒/条，每条摊到的是「约 24 次匹配（120 ms）+ 2.5 次 PNG 解码（82 ms）」这种实打实的识别工作量。要往下走，只能减少**每条用例要看的东西**，三条路各有代价：

| 路径 | 估算收益 | 代价 |
| --- | --- | --- |
| 合并两个世界首领回放（business_replay 与 remaining_routes 各有一份双场回执） | ≈25 秒 | 两份录制的帧与断言不同，合并等于改覆盖面，需逐条给出旧断言的新位置 |
| 回放内跳过弹窗守卫（录制声明「本轨迹无弹窗」） | 回放类 30%~40%，约 50~60 秒 | 识别契约变更：等于相信录制标注，需维护者拍板 |
| 把 360 秒改为阶段性目标（先按 600 秒） | — | 验收口径变更，需用户同意 |

按现有语义，**735 秒 / 约 460 MiB 是本轮的天花板**；再往下走属于上面那条需要拍板的范围。

### 5. 最终验收和防复发

- [x] 在最终树使用统一入口跑全量。建议命令为 `& $python -m auto_game_unified.tools.check --full`。核对日志里只有一次全套 pytest 启动，记录同一轮的 pytest 墙钟、峰值、功能退出码、节点计数和通过或跳过统计。
- [x] 对照基线节点清单与案例分布。保留真实截图识别、真实 OCR、生产 Runner 接线和消费、重试、未知页、手动停止等关键反例。任何 skip 变化都记录具体原因。因减少重复执行而合并用例时，交付旧节点到新断言的映射。
- [x] 两轮均通过功能检查且同时 ≤360 秒、≤400 MiB，才标为性能达标。若任何一项超线，交付实际值、最近一次峰值的节点和剩余耗时最大的模块，继续从测量证据定位。
- [x] 保留默认入口单进程的自动回归、共享回放零真实等待的测试护栏，以及最近一次已通过基准的慢项排名。以后增加跨端长回放、全局资源或模型时，在对应变更中给出增量耗时与峰值，仍按贡献指南决定定向测试与全量的触发范围。
- [x] 按仓库要求运行适用的编译、Ruff、mypy、测试和 `git diff --check`。切分提交方便审阅，提交、合并、发布按维护者授权执行。

## 四、接手后的交付记录

| 需要回报 | 内容 |
| --- | --- |
| 基准身份 | 提交 `1ccbbd7`（main）。工作树 `D:/AI/codex/wt_full_perf/auto_game_unified`，分支 `perf/single-process-full-tests`（`git worktree add --no-track`，不动主工作树及其未跟踪改动）。解释器 `D:/AI/codex/auto_game/.venv/Scripts/python.exe`：Python 3.13.14、pytest 9.2.0、OpenCV 4.11.0、NumPy 2.4.6、onnxruntime 1.31.1、PySide6 6.12.0、psutil 5.9.8。入口 `python -m auto_game_unified.tools.check --full`，单进程、不分片；`EPIC7_CHECK_WORKERS` 未设置。基线期间没有其他全量测试同时跑。 |
| 前后对比 | **基线（1ccbbd7，直接单进程 pytest）**：墙钟 1159.63 秒，pytest 自报 1155.31 秒；`peak_wset` 1159.1 MiB，进程树 1297.0 MiB，系统最低可用 384.5 MiB；退出码 0；3742 passed、59 skipped、1292 subtests（3801 节点）。<br>**第一版（任务 1～3）**：统一入口两轮 692.41 与 806.73 秒，峰值 1027 与 960 MB，功能全绿。<br>**第二版（任务 4 的两项）**：统一入口 737.45 秒、峰值 476 MB（进程树和）；直接 pytest + 进程级连续采样 804.74 秒、pytest 峰值 458.9 MiB / 进程树 468.9 MiB、系统最低可用 615.8 MiB；带用例标签的复测 757.38 秒、进程树 470.7 MiB。三轮功能全绿（3749 passed、59 skipped、1292 subtests，3808 节点），入口退出码 0。<br>**差距**：耗时 737～805 秒，距 360 秒还差 377～445 秒；峰值 459～476 MiB，距 400 MiB 还差 59～76 MiB（已从 1159 降下来，降幅约 60%）。墙钟在本机波动 9%～16%，判定需要固定测量条件。 |
| 关键证据 | **世界首领 `[emulator]/[pc]`**：40.15 秒 → 19.35 秒（单测进程墙钟 42.56 → 21.63 秒），断言一字未改。<br>**倒计时单文件**：832.4 MiB / 13.79 秒 → 245.4 MiB / 10.71 秒，32 项全过，真实小时、分钟、读不到三条反例都还在。<br>**共享回放四文件**：439.3 秒 → 149.6 秒（JUnit 实测合计）。<br>**峰值归因**：① 基线 1159 MiB 里约 590 MiB 是落盘用例误建的**第二个** RapidOCR 实例；② 第一版 1054 MiB 是「一路爬」而非单点，RSS 前 138 条用例就从 77 MB 爬到 351 MB，而模板缓存 19.5 MB + 匹配缓存 410 条 + 夹具缓存 30 MB 合计只有约 50 MB ⇒ 大头是**已释放但留在工作集里**的页；③ 交还工作集后单条最高的是 `test_shared_pc_business_replay.py::test_world_boss_default_two_battles_receipt_and_closeout[pc]` @ 423 MiB，原因是同一用例把同一批录制帧解码了两三份（`_world_boss_battle()` 被调两次、`_closeout()` 又取一次大厅页）。<br>**两组对照**：交还工作集 9 文件 A/B —— 峰值 417 → 169 MiB、墙钟 40.17 → 31.90 秒；录制帧复用 —— business_replay 峰值 → 260.8 MiB、remaining_routes → 275.0 MiB。<br>**缓存单变量短测**：同一组四个文件 `EPIC7_MATCH_CACHE=0` 峰值 687.9 MiB / 53.4 秒，默认 682.5 MiB / 44.8 秒 ⇒ 匹配缓存不是累积主因，不往这个方向改。<br>**第二版全量耗时前十**（JUnit，合计 786.9 秒）：business_replay 63.8、remaining_routes 57.1、navigation 34.6、hero_synthesis 32.1、community_redeem_receipt 27.7、scenarios 26.3、v65_desktop_window 25.4、labyrinth_stone 25.0、community 23.9、route_acceptance 21.0。<br>**原始记录**：`D:/Cache/Temp/auto-game-full-perf-20261202-31854c0f/` 下的 `baseline.*`、`junit-after.xml`、`check-full-round1/3.log`、`check-full-trim.log`、`check-full-v2.log`、`final-r1.json`、`labeled.json`、`profile-trim.memory.json`、`cache-probe-early/trim.jsonl`、`countdown-before/after.json`、`worldboss-before/after.json`。 |
| 变更范围 | `tools/check.py`：`run_tests(..., *, full=False)`，全量收敛成唯一目标 `auto_game_unified/tests` 并跳过 `choose_workers`/`_run_parallel`；功能结论先由 `_judge` 归类，峰值超线在归类之后单独判失败（旧写法把超线折成退出码 1，再被「非零 + N passed = 清理误报」放行）。<br>`tests/test_check_gate.py`：新增 `SingleProcessFullRunTests` 7 项，并把「PR 回退全量」那条补成「只 `subprocess.run` 一次 + 目标只有一个完整目录」。<br>`main.py`：`run_mode()` 建 `Epic7Navigator` 时传入同一份 `sleep`（生产回落到 `time.sleep`）；`_build_daily_probe`、`_build_daily_probe_reading_account`、`inspect_side_story_countdown`、`_inspect_countdown_with_interval` 沿原构造路径透传，且 `sleep is None` 时**不传这个关键字**，生产调用一字未变。<br>`tests/conftest.py`：新增 autouse 的 `_release_working_set_after_each_test`，每个用例收尾 `EmptyWorkingSet` 把工作集交还系统（`EPIC7_TEST_TRIM_WS=0` 可关）。只影响测试进程。<br>`tests/test_shared_pc_business_replay.py`、`tests/test_shared_pc_remaining_routes.py`：`_frame()` 加按用例清空的解码缓存，同一张录制帧只留一份。<br>其余测试侧：倒计时落盘 helper 加 `read_account` 替身；remaining_routes 增加「每个导航器都拿到回放 sleep」的护栏；scenarios 的巡检回放传虚拟等待。<br>**节点映射**：3801 → 3808，新增 7 项全部是上面那组护栏；skip 59 → 59，无用例合并、无断言迁移。<br>**过程中真实踩到的失败**：① `test_daily_tasks.py::test_the_24h_gate_lets_a_stale_reading_through` 与 `::test_pc_batch_uses_shared_segment_probe_and_keeps_countdown_inspection` 按精确关键字断言下游调用，被无条件 `sleep=None` 打红 —— 改成「仅回放才传」后恢复；② 一条 `test_docs_index.py::test_handover_notes_carry_metadata` 红过，原因是本文件被带 BOM 写回，与代码无关。<br>**仍有的风险**：① 峰值 459～476 MiB 仍高于 400，且目前**不知道**剩下的 60～76 MiB 落在哪一条（连续采样与每用例采样给的数不一致，需要一次二分定位）；② 弹窗守卫 `Epic7GlobalPopupGuard` 仍用真实 `sleep`+真实 `monotonic`，**故意不改** —— 它的 `_dismiss` 是 while 循环、按真实时间判失败，换成空函数会变成忙等；③ 时间侧最大头已是每帧的匹配计算量（每条回放用例约 2 秒/帧），不是等待，360 秒要靠减少每帧工作量才可能到。 |

本交接单交付方案和已有对照证据。当前正式入口、现有测试范围及全部验收结果由接手 Agent 在实际执行的工作树记录。
