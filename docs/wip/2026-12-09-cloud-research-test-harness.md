---
route: 云端并行全量研发测试基础设施
status: in-progress
owner: ChatGPT / 维护者
started: 2026-12-09
next_step: 已确认Qt退出修复及四进程标定；稳定子测试标签、内存自适应及新目标分档已开发，重新资格验证后将新冻结计划接入后续研发候选，本机双进程必须有本机安全实测。
---

# 云端快速研发与正式验收的分层

维护者要求后续统一使用研究好的快速测试基础。复用tools/check.py已有耗时估计及pytest入口，采用少量长生命周期均衡分组，不采用定向入口的退出码宽免，不修改正式--full、现有测试/生产逻辑、正式360s/400MiB或0016发布门禁。历史3436节点264.2s/399.4MiB是旧版记录而非当前成绩；历史OpenCV 1/2/4线程85.10/85.38/82.46s局部收益小，暂不变native线程。已有三个单进程实验继续。

新入口从仓库父目录 python -m auto_game_unified.tools.research_full_tests --calibrate --output <外部空目录>（仅Windows GitHub Actions）。同runner同冻结代码：完整目录单进程基准，按其实际JUnit文件耗时做LPT均衡分组，单波2/4进程、组内字典序、桌面UI文件族共置，文件不丢不重，完整原测试及新增工具单测，CPU affinity不足则明确不试4路。每进程OpenCV/ORT/BLAS 1线程、20k匹配LRU、逐用例修剪，夹具总预算128MiB平分（此为研发配置差异，不归因纯进程数），隔离每片basetemp/log/data/metrics，采集每片实际线程/缓存配置及进程资源。严格要求每片exit0，收集节点恰好一次且全部执行，逐阶段及真实子测试report多重集、JUnit节点/结果/跳过原因、终端子测试数与单进程基准一致。禁止根据通过数相同放行。记录同时采样进程树RSS/私有内存、历史峰值和各pytest真实峰值；200ms采样可能漏瞬时峰值，历史峰值和并非同时真实内存。云端研发保护线2GiB并发RSS、1GiB可用内存，超限停测而非扩大本机预算。2GiB是研发保护线不是400MiB新标准。仅保存允许的环境信息，不导出密钥。

标定计划只接受与基准等价且正收益的配置作为研究推荐，冻结plan-N.json；后续性能候选在同runner、相同计划、相同配置下使用 --plan <artifact plan> --baseline-arg=... --candidate-arg=...，完整AB，正收益才反序，任何节点差异停止。需同样的测试库存；候选新增测试文件则重新标定或审核新计划，不盲用旧计划。分片改变全局缓存/执行次序、route acceptance可能重新收集，缓存型优化收益需最终单进程复验。正式回归仍完整单进程，不以研究产物冒充可复用的发布通过记录。标定前不存在已证明的默认档位；未自动合并。当前无法执行本机钩子，CI负责真实检查，后续独立评审工具与实测并移除WIP、在现行研发说明中登记入口。

## 首次标定阻塞及新方案依据

CI 48209273271 / artifact 16241594398实际下载核对：4逻辑CPU、2物理核心、16378.75MiB，199个测试文件；完整serial 1662.801s、4386收集/JUnit节点、14456阶段/子测试report、1357子测试、真实pytest峰值349.219MiB。双进程原34波到第16波852.703s，首波同时RSS570.422MiB、可用内存13191MiB；第17波slot0 297通过3子测试、12.95s、metrics正常写出，但最终Windows 3221225477 (0xC0000005)；另slot1 33通过，非内存保护中断。该15文件顺序为原始plan逐项读取，其中包含Qt arky及QQ dialog，源码确认两者均创建/复用QApplication；不能据此断言Qt根因，退出阶段未得到栈。不得宽免非零退出或删测试。原调度把文件按耗时而非原始顺序运行，68个潜在进程、每波等待最慢组，大量重复收集/启动。新调度把GUI族共置、组内恢复字典序，按当前serial耗时LPT均衡到少量长进程，保留2GiB并发RSS护栏、所有结果验证。先在同一runner复现旧失败波，再排序同波两次，记录每次实际退出和结果；开启faulthandler；两次排序未稳定即停止完整标定。原顺序能否复现需看结果。4/2完整配置独立失败记录，不能将失败视为通过；只有与同runner单进程全量账本等价、正收益才可推荐。artifact改为严格列举研发账本、日志、JUnit、配置，避免收集每个测试的临时业务文件。排序与进程数同时改变，不能归因单个因素；本机正式标准不变。

## 当前原生退出定位与测试夹具修复候选

CI 48216020918原顺序一次、排序两次均297通过3子测试后0xC0000005；faulthandler三次均Garbage-collecting / no Python frame，排除仅排序即修复的假设，尚无原生模块级栈。核当前test_desktop_qt_arky.py只window.close()；test_v65_desktop_window.py已有close→deleteLater→sendPostedEvents(DeferredDelete)→processEvents，QQ dialog也有deferred delete。采用同款测试对象生命周期清理候选，不改业务或断言，不以close代替销毁，不修改正式门禁。独立诊断工具同runner暂用git show固定旧文件内容执行Arky单文件、QQ单文件、Qt两文件、原失败分片独跑、原失败分片双进程，恢复候选文件后重复相同目标及双进程两次；finally恢复候选。记录真实exit，原失败若仍有完整账本可对照节点/阶段/子测试/JUnit，绝不将崩溃标为成功。要求原双进程失败复现、修复后的全部对应实验exit0且账本一致，才允许完整标定；否则保留证据停止，不宣称根因已解决。此诊断需完整checkout以git show读取旧提交（工作流fetch-depth:0）。三项视觉组合独立运行48218168237已进入全量阶段，不等待本专项。

## 已获证据与分档目标（维护者授权2026-12-09）

CI 48222222191 / artifact 16248077743：修复前原分片单独及双进程均0xC0000005，补齐Qt窗口销毁后所有五组对应实验退出0且完整已执行账本一致；完整单进程1134.916s、4进程464.600s（59.06%净缩短，采样RSS796.559MiB、private2204.457MiB），4387节点/14459报告/1357子测试及JUnit摘要全等价。2进程623.319s（45.08%）RSS579.070MiB、private1485.602MiB，收集及JUnit摘要一致，但完整报告摘要不同。直接下载原始artifact逐条Counter对比：仅两条test_route_contract.py::RouteContractValidationTests::test_action_evidence_two_ways_pass子测试的SubtestContext字符串中frozenset({'stamina','reward_notice'})顺序互换，两个模式、其他字段、结果均相同。保留原契约和断言，改为唯一mode标签；不做全局模糊字符串归一化。重新完整标定新账本和新增单测库存，不复用旧plan的等价布尔值。新版冻结计划必须保存完整串行结果摘要，所有后续paired结果与它严格一致，任意pytest选择参数不接受；三个已登记试验插件可独立off/reuse/verify。不同测试库存需重新资格验证。

| 模式 | 阶段目标 | 挑战目标 | 启动与运行护栏 |
|---|---:|---:|---|
| 云端研发4进程 | 360s | 300s | 4逻辑CPU可用、已验证冻结计划；总采样RSS≤2048MiB，机器可用≥1024MiB |
| 本机研发2进程 | 600s | 450s | 启动可用≥3072MiB、≥2逻辑CPU、双进程合格计划；总采样RSS≤768MiB，private≤2048MiB，可用≥768MiB |
| 本机研发1进程 | 900s | 720s（后续600s） | 启动可用≥1024MiB；采样RSS≤512MiB，private≤1536MiB，可用≥768MiB |
| 正式本机验收 | 360s | — | 原check --full，实际pytest工作集≤400MiB，单进程/单线程不变 |

四进程464.600→360s仍需22.51%净缩短；300s挑战需35.43%，不能把并行收益与视觉算法收益简单相加。双进程目标是待本机验证的工程目标，不是已测成绩；本机可用内存曾只有234.9MiB、两套并发11.8MiB，禁止为追求并行而突破护栏。低于1GiB拒绝启动；未验证计划或1~3GiB时自动单进程。运行中采样超限中止进程树，不在同一比较中降档、不放行不完整账本。冻结配对必须固定配置，低内存拒绝继续。采样不是严格瞬时峰值，正式400MiB仍以实际pytest高水位为准。内存门槛是初始保守值，需本机试验，不表示一定不会有系统压力。禁止本机同时运行多套全量。

从包父目录执行（输出需全新目录、仓库外）：\n\n- 云端资格标定：`python -m auto_game_unified.tools.research_full_tests --profile cloud --calibrate --output cloud-calibration`。\n- 本机首次安全标定：`python -m auto_game_unified.tools.research_full_tests --profile local --calibrate --output local-calibration`（不足3GiB不跑双进程，结果未出不放行）。\n- 本机自适应研发：`python -m auto_game_unified.tools.research_full_tests --local-run --output local-research`；仅有新版本已合格的双进程冻结计划时追加`--plan local-calibration/plan-2.json`，启动不足3GiB降单进程，低于1GiB拒绝；若指定的计划库存或账本不符则失败。\n- 后续配对：同一资格计划与独立插件三元组，`--baseline-arg=-p --baseline-arg=auto_game_unified.tests.source_match_trial --baseline-arg=--source-match=off`，candidate同样方式改reuse，严禁-k等改变覆盖参数。\n- 正式验收仍执行`python -m auto_game_unified.tools.check --full`，不通过研发入口替代。

本轮新增模式和护栏单测、稳定子测试标记及计划完整串行摘要校验，正式check未改。已通过的Qt诊断不随每次普通调度变更重复跑，历史原始证据保留。本地hook未执行，云端再资格验证进行中。
