---
route: 单进程全量测试提速与降内存（执行交付）
status: in-progress
owner: WorkBuddy Agent（接手 Codex 的交接单 docs/wip/2026-12-01-single-process-full-tests.md）
started: 2026-12-02
next_step: 正式单线程基线 635.19 秒、309.92 MiB，600 秒阶段线仍差 35.19 秒。按真实识别输入继续计量模板匹配和缓存键的耗时，先验证可复用的等价计算。详见第九节。
---

# 交付单：单进程全量从 19 分钟 / 1.1 GB 降到 11~13 分钟 / 约 460 MB

> 这份是**执行交付单**：方案与逐条验收口径在 `docs/wip/2026-12-01-single-process-full-tests.md`，
> 这里是「做到了什么、差多少、为什么差、下一个人从哪儿接」的汇总。合并进 main 后按惯例删除。

## 一、现在做到哪一步

全量已经是**一个 pytest 进程跑完整个 `auto_game_unified/tests`**（不再分波重启），功能全绿。
`python -m auto_game_unified.tools.check --full` 两轮实测：**737.45 秒 / 峰值 476 MB**、
**804.74 秒 / pytest 峰值 458.9 MiB**，3749 通过、59 跳过、1292 subtests、3808 节点，退出码 0。

- 时间：1155.31 → 737~805 秒（**−30%~−36%**）
- 内存：1159.1 MiB → 459~476 MB（**−59%~−60%**）
- 验收线 **360 秒 / 400 MiB 都没到**：还差 377~445 秒、59~76 MiB。

| 指标 | 基线 1ccbbd7 | 现在 | 目标 |
|---|---|---|---|
| 全量墙钟 | 1159.63 秒 | 737.45 / 804.74 秒 | ≤360 秒 |
| pytest 峰值 `peak_wset` | 1159.1 MiB | 476 MB / 458.9 MiB | ≤400 MiB |
| 进程树峰值 | 1297.0 MiB | 476 / 468.9 MB | 参考值 |
| 系统最低可用物理内存 | 384.5 MiB | 615.8 MiB | 参考值 |
| 用例 | 3742 通过 / 59 跳过 / 3801 节点 | 3749 通过 / 59 跳过 / 3808 节点 | 全绿 |

> 两轮的测量方法不同（一轮走统一入口、峰值取进程树和；一轮直接 pytest + 进程级连续采样），
> 所以秒数与 MB 不能逐位对比。**本机墙钟波动 9%~16%**，单轮结论不可靠 —— 这一条是下面
> 「时间为什么到头」的前提。

## 二、已经改了什么

七个提交，按可审阅顺序：

| 文件 | 改了什么 / 为什么 |
|---|---|
| `tools/check.py` | `run_tests(..., *, full=False)`：全量把目标收敛成整个 `tests` 目录、跳过 `choose_workers` 与 `_run_parallel`，一次进程跑完（原来按耗时装箱拆成十几波串行重启，每波重导一遍模块）。同时把「功能结论」与「性能结论」分开判：旧写法把峰值超线折成退出码 1，紧接着又被 `_judge` 的「非零 + N passed = 清理误报」放行，导致 1159 MB 那轮也判通过。 |
| `tests/test_check_gate.py` | 新增 `SingleProcessFullRunTests` 7 项：只启动一次、目标是完整目录、JUnit/日志唯一、选型等于全量时同走单进程、定向多文件仍分片、`--plan` 纯预览、全绿但超线仍失败、清理误报照旧放行。另把「PR 回退全量」补成「只 `subprocess.run` 一次」。 |
| `main.py` | `run_mode()` 建 `Epic7Navigator` 时传入同一份回放 `sleep`（生产回落到 `time.sleep`）；`_build_daily_probe`、`_build_daily_probe_reading_account`、`inspect_side_story_countdown`、`_inspect_countdown_with_interval` 沿原路径透传，且 `sleep is None` 时**不传这个关键字**（下游有按精确关键字断言的替身）。 |
| `tests/test_epic7_side_story_countdown.py` | 三条落盘用例共用的 helper 加 `read_account` 替身：它们只验「账本→落盘」，却顺带建了**另一个** RapidOCR 实例（`account_profile._engine`，默认 `det_limit_type`，与倒计时引擎不共用）。整文件 832.4 → 245.4 MiB、13.79 → 10.71 秒。 |
| `tests/test_shared_pc_remaining_routes.py` | 新增护栏：回放里建出来的**每个**导航器都必须拿到同一个虚拟 `sleep`（盯依赖透传，不盯秒数，机器快慢不会把单元测试打红）。 |
| `tests/test_shared_pc_scenarios.py` | 巡检回放传虚拟等待（之前这条路径连 Runner 的 sleep 都没换）。 |
| `tests/conftest.py` | 每用例收尾 `EmptyWorkingSet` 把工作集交还系统（`EPIC7_TEST_TRIM_WS=0` 可关）。只改测试进程。 |
| `tests/test_shared_pc_business_replay.py`、`test_shared_pc_remaining_routes.py` | `_frame()` 加按用例清空的解码缓存：同一张录制帧只留一份（`_world_boss_battle()` 被调两次、`_closeout()` 又取一次大厅页，每次都是 6.7 MB 的独立数组）。 |

**每一项的独立效果（同一解释器、单测进程、连续采样）**

| 改动 | 前 | 后 |
|---|---|---|
| 落盘用例的账号 OCR | 832.4 MiB / 13.79 秒 | 245.4 MiB / 10.71 秒 |
| 导航器 + 巡检用虚拟等待 | 世界首领双方 40.15 秒 | 19.35 秒 |
| 共享回放四文件 | 439.3 秒 | 160.8 秒 |
| 每用例交还工作集（9 文件 138 条 A/B） | 417 MiB / 40.17 秒 | 169 MiB / 31.90 秒 |
| 录制帧复用 | business_replay 423 MiB | 260.8 MiB |
| 全量 | 1155.31 秒 / 1159.1 MiB | 737~805 秒 / 459~476 MiB |

节点从 3801 变 3808，多出的 7 项全是新加护栏；skip 59 → 59；**没有合并用例、没有替换断言**。

## 三、没做完的是什么

- [ ] **峰值进 400 MiB**（还差 59~76 MiB）。剩余峰值**尚未定位**：连续采样给 459、每用例采样给 426，两者对不上；最后一次带用例标签的定位跑到一半被中断。做法已备好：按半套二分（先跑前半 170 个文件），把越过 450 MiB 的那条抓出来。
- [ ] 任务 4 剩下的三行：①「同一截图被多轮用于测试不同断言」——`business_replay` 与 `remaining_routes` 各有一份世界首领双场回执，断言集合尚未合并；②「OpenCV/ONNX 原生工作集」——没做最小单例复现；③「桌面控件」与「大目录扫描」——`test_anchor_ledger.py::test_frame_pool_is_sorted_and_ratio_filtered` 单条仍要 19~24 秒，而 `frame_pool()` 只在一条用例里调用，缓存无从共享。
- [ ] 任务 0 的两个小验证：①采样器没做「已知分配 300 MB」标定（拿什么证明它盯的是真正执行 pytest 的那个进程）；②没记页交换/系统竞争，只记了进程树峰值与系统最低可用内存。
- [ ] 弹窗守卫 `Epic7GlobalPopupGuard` 仍用真实 `sleep` + 真实 `monotonic`——**故意不改**：它的 `_dismiss` 是 while 循环、按真实时间判失败，换成空函数会变成**忙等**，比现在更糟。
- [ ] 360 秒目标未达成（见下一节）。

## 四、为什么说「时间到头了」

不是感觉，是量出来的。两处 cProfile（单文件）：

- `test_navigation.py`（41.4 秒 / 118 条）：`matchTemplate` **14.3 秒**（2831 次 × 5.0 ms）、PNG 解码 **9.7 秒**（291 次 × 33 ms）、取指纹 **6.1 秒**（84948 次哈希，整屏一次 3.5 ms）、`cvtColor` 1.2 秒。三样合计 30 秒 / 41 秒。
- 世界首领回放单条（8 秒）：OCR 40%（11 次 × 0.56 秒）+ 匹配 40%。**但不能外推**：八个大文件合计 322 秒，OCR 只有 21 秒（6.5%）。

四条最有希望的路，都做了同条件 A/B，**全部无效或有害**：

| 试过的 | 结果 | 处理 |
|---|---|---|
| 同一帧指纹按对象缓存（省掉 40 个模板对同一整屏重复 sha256） | 开 85.78 / 84.26 秒，关 86.72 / 84.32 秒 ⇒ 差 ≤1% | 撤回 |
| 弹窗守卫「这一帧没有弹窗」结论缓存 | **39 条用例直接红**：守卫的语义是同一帧也要每次重判，`test_battle_confirm_submission_survives_a_plain_frame` 一类正是拿跨帧重复验状态 | 撤回 |
| OpenCV 线程数 1 / 2 / 4 | 85.10 / 85.38 / 82.46 秒，最多 3%，多任务机器上更不稳 | 不做 |
| OCR 结果缓存扩容（48 → 2048 条、按摘要做键） | OCR 总量本来就小、重复率低，实测无收益 | 撤回 |

**结构性原因**：737 秒 ÷ 3808 条 ≈ **0.19 秒/条**，每条摊到的是「约 24 次匹配（120 ms）+ 2.5 次 PNG 解码（82 ms）」这种实打实的识别工作量——没有可白拿的重复。要到 360 秒（0.09 秒/条），必须让每条用例**少看东西**，那是改覆盖面或改识别契约，不属于「优化」。

## 五、下一个人第一步该干什么

先定位剩余峰值（一条命令，约 6 分钟跑前半套）：

```
$auditDir = 'D:/Cache/Temp/auto-game-full-perf-20261202-31854c0f'
$python = 'D:/AI/codex/auto_game/.venv/Scripts/python.exe'
Set-Location 'D:/AI/codex/wt_full_perf'
$env:SAMPLE_STATE = "$auditDir/node-state.json"; $env:NODE_STATE_OUT = $env:SAMPLE_STATE
$env:PYTHONPATH = $auditDir
& $python "$auditDir/run_with_labels.py" 'D:/AI/codex/wt_full_perf' "$auditDir/half.log" `
    "$auditDir/half.json" -- -m pytest -q -p no:cacheprovider -p node_state `
    "--basetemp=$auditDir/bt-half" (Get-ChildItem auto_game_unified/tests -Filter 'test_*.py' |
    Sort-Object Name | Select-Object -First 85 | ForEach-Object { "auto_game_unified/tests/$($_.Name)" })
```

`half.json` 里的 `top_nodes_by_peak` 就是「峰值落在哪条」；对那条按 `business_replay` 的
「同一帧只解码一份」同款思路处理（先看它同时持有几份整屏数组）。

时间侧若还要推进，只有三条路，任选其一但**都需要拍板**：

| 路径 | 估算收益 | 代价 |
|---|---|---|
| 合并两份世界首领回放 | ≈25 秒 | 两份录制帧与断言不同，合并等于改覆盖面，需逐条给出旧断言的新位置 |
| 回放内跳过弹窗守卫（录制声明「本轨迹无弹窗」） | 回放类 30%~40%，约 50~60 秒 | 识别契约变更：等于相信录制标注 |
| 把 360 秒改为阶段性目标（先 600 秒） | — | 验收口径变更 |

## 六、坑（试过但没用的）

- **`peak_wset` 是单调高水位**：只裁当前工作集不会把它压下来；反过来，只有让「任何瞬间都不越线」才能改它。这也是为什么「每用例交还工作集」有效（进程根本没爬到那么高），而「跑完再裁」无效。
- **本机墙钟波动 9%~16%**（同一棵树 737 / 757 / 805 秒）。任何小于 5% 的改动都必须**同条件 A/B 两轮**，否则会把机器波动当成优化写进结论——我第一版就是这么把 786.9→734.6 误当成收益的。
- **`Set-Content -Encoding utf8` 在 PowerShell 5.1 会写 BOM**：改 `docs/wip/*.md` 会让 `test_docs_index.py::test_handover_notes_carry_metadata` 红。用 Edit 工具或 `[IO.File]::WriteAllText(..., UTF8Encoding($false))`。
- **提交信息文件同理要无 BOM**，否则 commit 标题前面会多一个不可见字符。
- **透传可选参数时「不传」≠「传 None」**：`test_daily_tasks.py` 有两条按精确关键字断言下游调用，无条件传 `sleep=None` 会直接打红。
- **守卫不能缓存「无弹窗」结论**：见上一节，39 条用例否掉。
- **`_match_key` 单次整屏 3.5 ms 看着可恨，但不是瓶颈**：整屏 `matchTemplate` 是 153 ms，缓存命中路径本来就只要 3.5 ms；把它优化到 0 也换不回 1%。
- **`EmptyWorkingSet` 一次约 4 ms**：3800 条无条件调用约 15 秒；我试过「按 RSS 阈值触发」，只省下不到 1% 还让峰值行为变得不可预测，所以维持无条件。

## 七、复现与证据

- 工作树：`D:/AI/codex/wt_full_perf/auto_game_unified`，分支 `perf/single-process-full-tests`（`git worktree add --no-track`，主工作树未动）。
- 解释器：`D:/AI/codex/auto_game/.venv/Scripts/python.exe`（Python 3.13.14、pytest 9.2.0、OpenCV 4.11.0、NumPy 2.4.6、onnxruntime 1.31.1、PySide6 6.12.0、psutil 5.9.8）。
- 跑全量：`python -m auto_game_unified.tools.check --full`（在 `D:/AI/codex/wt_full_perf` 下）。
- 原始记录：`D:/Cache/Temp/auto-game-full-perf-20261202-31854c0f/` —— `baseline.*`（基线）、`junit-after.xml` / `junit-final-r1.xml`（每文件耗时）、`profile-after.memory.json` / `profile-trim.memory.json`（每用例峰值）、`cache-probe-early.jsonl` / `cache-probe-trim.jsonl`（交还工作集的 A/B）、`countdown-before/after.json`、`worldboss-before/after.json`、`peak-shared4-trim.json`、`check-full-round1/3.log`、`check-full-v2.log`、`check-full-trim.log`、`final-r1.json`、`ocr-probe-bigfiles.json`（八文件 OCR 占比）、`prof-nav.prof` / `prof-wb.prof`（cProfile）。

## 八、2026-12-02 晚接手：两项改动与同口径复测

### 改了什么

| 文件 | 改动 | 单文件 A/B |
|---|---|---|
| `tools/report_anchor_ledger.py` | `frame_pool()` 打开 PNG 时传 `formats=["PNG"]`，绕开测试进程的 `Image.open` 解码缓存，只读头部取 `size` | `test_frame_pool_is_sorted_and_ratio_filtered` 23.45 → 0.17 秒；513 个路径与旧口径逐项相同（pc+emu），坏图/错比例照旧跳过 |
| `tests/test_shared_pc_daily_combo.py` | 三个业务路线按段惰性加载、离段释放；成就→圣域、圣域→倒计时切换时丢掉上一段整屏，大厅页跨段保留，构造灰页后 `del grey` | 单文件 emu 357.8→265.1 MiB、pc 388.8→305.0 MiB；动作次序、路由切换、回大厅与回执断言原样通过 |

`test_anchor_ledger.py` 新增两条回归：坏图/错比例过滤（小临时目录），以及「读尺寸不解码像素」（盯 `ImageFile.ImageFile.load` 零调用）。
`test_shared_pc_daily_combo.py` 因释放帧后 `achievement_steps` 会被清空，新增 `achievement_action_count` 保留「前 7 个成就动作」这条断言的计数。

### 同口径结果（0.5 秒采样，`peak_wset` 取真正执行 pytest 的子进程）

| 轮次 | 墙钟 | pytest 峰值 | 结果 |
|---|---|---|---|
| 改动前（a3c3e4a 记录） | 737 / 805 秒 | 476 / 458.9 MiB | 3749 通过 |
| 这次 第 1 轮（直接 pytest） | 785.4 秒 | **373.3 MiB** | 3751 通过 / 59 跳过 / 1292 subtests，退出码 0 |
| 这次 第 2 轮（直接 pytest + JUnit） | 931.9 秒 | **370.4 MiB** | 同上 |
| 这次 正式入口 `check --full` | 933.7 秒 | **372 MB**（工具口径） | 静态 compileall/ruff/mypy 全过，退出码 0 |

- 内存：两轮直接 pytest + 正式入口**均 ≤400 MiB**，较改动前 458.9~476 降约 **85~105 MiB**，工程目标达成。
- 时间：仍 **785~934 秒**，未到 360 秒。第二轮偏慢是本机整体负载（WorkBuddy ~2.8 GB、Edge 多进程；运行中系统可用内存最低 234.9 MiB），非改动回退。
- 高水位上涨节点（第 1 轮）：`business_replay` 的 pet/craft（273→327）→ `daily_combo` 的 pc 段（333→366.5）→ `remaining_routes` 月塔 `moonlight_theater`（373.3）。`daily_combo` 在整轮里由改前 460.6 降到 366~368，是本轮内存达标的主因。
- 采集曾作废一轮：机器上另一工作树 `wt_vision_classes` 同时在跑全量 pytest，采样到 824 秒且系统可用内存一度 11.8 MiB；已等其结束后重测，作废记录在 `full-after1.json`。

### 时间侧结论与下一步

改后的每文件耗时（`junit-clean2.xml`）：`business_replay` 72.3、`remaining_routes` 68.2、导航识别 42.9、`labyrinth_stone` 34.9、社区状态机 32.0、桌面 28.9。世界首领两份回放仍是最大单点（pc 约 10.3 + 10.0 秒等），但**合并等于改覆盖面**，需逐条给出旧断言的新位置并由维护者拍板。已核对：`test_route_acceptance.py` 不重复启动 pytest 收集；仅 `test_check_gate.py` 按验证需要启动辅助 pytest，属保留项。PNG 扫描一项已省约 18 秒。

原始记录补充在本目录：`clean1.json` / `clean2.json`（同口径两轮）、`junit-clean2.xml`（新慢项）、`check-full-final.log`（正式入口）、`measure_full.py`（采样器：记录执行进程 `peak_wset`、高水位上涨节点、进程树瞬时占用、私有提交与系统可用内存）。

> 未提交改动：工作树仅修改上述 3 个源文件与本交付单，等待维护者确认后再切分提交。

## 九、2026-12-03 单线程基线复核

正式全量使用相同虚拟环境，从工作树父目录执行 `python -m auto_game_unified.tools.check --full`。测试内将 OpenCV、ONNX 和正式启动环境的 BLAS 计算线程设为 1。Windows 由执行测试的进程保存自身峰值，正式入口按 400 MiB 对照。48 MiB 定量分配验证识别的是执行进程，区分了 Windows 虚拟环境启动器。路线验收组在完整测试会话中复用真实节点，独立验收命令及定向测试仍使用真实收集器。原先关于路线验收组没有重复收集的判断已订正，单跑该组时实测四次收集约 13.1 秒。

| 配置 | pytest 墙钟 | 工作集峰值 | 整机最低可用内存 | 结果 |
| --- | ---: | ---: | ---: | --- |
| 保留的单线程基线 | 635.19 秒 | 309.92 MiB | 5508.3 MiB | 3756 通过，59 跳过，1292 subtests |
| 120 MiB 阈值回收试验 | 721.32 秒 | 307.71 MiB | 1556.5 MiB | 同上 |

两轮通过编译、Ruff、mypy 与测试门禁，采样期间均未观测到其他 pytest。与上一轮 JUnit 对照，旧节点和跳过原因一致，新增三条回归。120 MiB 阈值的短测在两个顺序下都更快，试验全量少了约 1581 万次缺页，但未复现墙钟收益，已恢复逐用例回收。试验模板解码缓存只在样本中省 2.2 秒原生解码，保持为诊断记录。

122 条热点样本通过，匹配执行 26.4 秒，生成匹配缓存键 12.6 秒，图像解码 9.8 秒。下一批优先量化不同搜索区和预处理模式的重复计算，使用逐帧分数、位置和动作序列核对候选优化。600 秒阶段线和 360 秒最终线均待验。

证据目录为 `D:/Cache/Temp/auto-game-single-thread-f8a280be3a/`。其中 `check.log`、`summary.json` 和 `per-file.md` 记录保留基线，`trim120-full-1/` 保存对照全量，`hot-path-probe.json` 保存热点样本，`template16-probe-*.json` 保存模板解码对照。
