---
route: 测试架构治理
status: in-progress
owner: ChatGPT
started: 2026-12-08
next_step: 取得跨用例原子观测完整链路实验与本机B筛选；停止低收益微优化，优先审计高耗时文件职责。
---

# 交接单：全量测试性能专项

## 一、基线与边界

基线 9af43f4552643b9acd8906b6cdd2d2b18a7356ec；专项分支 chore/test-strict-result-reuse-trial。生产代码、阈值、原有扫描档位、正式测试默认路径及门禁均不因实验而改变。未经维护者授权不合并 main。

| 运行 | 墙钟 | 结果与内存 |
| --- | ---: | --- |
| [基线云端](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48008557837/job/147280628624) | 1123.28s | 4308 passed / 79 skipped / 1357 subtests |
| 本机 A_base_fault | 1257.6s | 4313 passed / 74 skipped / 1357 subtests；峰值工作集345.5MiB |
| 本机 A_attrib1 | 1446.6s | 同一节点集、4313 passed / 74 skipped / 1357 subtests；峰值工作集354.5MiB；探针扰动+15.0% |

本机 A_attrib1 归因（维护者提供 A-阶段结论-2.md / A_attrib1-attribution.md）：模板匹配633.8s、预处理177.4s、OCR161.9s、业务233.2s、框架及其他149.6s、图片读写88.3s、变化检测2.3s。独占按承载帧归属，残差归入框架及其他；原生叶子不重复相加。_match_key 110.8s、imwrite 32.3s、cv2.imdecode 58.6s、原生复制17.9s。Run D 夹具命中复制16.34GiB；形状重复不等于内容重复。不同运行不混算；全局 matchTemplate 次数不等于 best_match 独占执行次数。

## 二、共享回放与覆盖

- tests/business_replay.py 合并真实 Runtime 边界回放，保留各组2500/3500帧上限、原裁剪口径、实际窗口动作与坐标、虚拟等待和收尾检查。RecordedFrame 惰性加载；未访问的声明帧在结束时核验；Runtime 每次取得独立可写副本。
- 世界首领原 test_world_boss_default_two_battle_receipts 保留2/2→两场完整回执→0/2→两次受控返回的双端帧序列、原节点及业务断言。独立管理辅助队伍变体不变。企鹅 test_machine_keeps_buying_past_the_default_ten_rounds 保留原33帧真实识别与原节点，不采用类型化替身缩短长周期。
- [恢复覆盖后的严格筛选](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48078416975) 尚须取得结果。恢复前后样本不同，不比较墙钟差值；原节点、帧/动作覆盖以及其他公共回放仍须与基线逐项核对。
- tools/measure_full_suite.py 仍执行整个 tests 目录的单个 pytest，保存 JUnit、耗时、Windows工作集/提交峰值、CPU与缺页。PR/发布依决策0016执行；缺测不认定通过。目标为同环境完整套件<=600s，争取360–480s，峰值工作集<=400MiB。

## 三、候选筛选状态

[首轮五组定向实测](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48072399610) 各组独立 runner 内对照；不跨组比较绝对秒数，单轮不代表最终收益。

| 实验入口 | 当前证据 | 决策 |
| --- | --- | --- |
| --strict | 117.47→111.34s；3720次命中逐次一致 | 保留候选；[扩大路线](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48077538432)及原覆盖恢复后验证待取 |
| --prepare | [142.81→138.65s；69618次验证一致](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48076238131) | 保留候选；与前置匹配比较，防重叠收益 |
| 只读来源共享（已移除候选） | 140.90→141.08s | 无提速证据；原实验保留在 b7f0908 及首轮CI |
| --fixture-factorial | 128MiB回收开116.58s、关114.83s；64MiB回收开117.49s、关117.80s | 本机A4支持保留128MiB与逐测修剪 |
| --match-probe | 普通90519调用、84582命中；键12.47s、普通高斯17.21s；24954真实计算/15816内容重复/14.06s | 归因已取得；不把重复耗时当可全消除 |
| --ocr-probe | 366实际调用，26重复正向结果一致，3.08s；2个原样本跳过 | 暂停扩大OCR缓存 |
| 流式哈希（已移除候选） | [120.71→121.49s；29641次原键一致；流式7.77s vs 原键6.44s](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48076938060) | 无提速证据；原实验保留在 0b3ced6，恢复既有哈希 |
| --early-best | [148.58→133.43s，47164次逐次一致；工作集352.2→351.1MiB](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48077538432/job/147516394364) | 首选候选；非raw输入键控最终score/location，命中前避免预处理和旧键；与prepare同样本择优、不可相加 |
| --resize-template | [167.75→168.17s](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48077538432/job/147516393750) | 无提速证据，停止扩大 |
| --decode-template | [独立实验](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48078084068)待取 | 真实读取后、编码内容精确相同才复用；不跳过路径/版本检查 |

保留候选通过 `python -m auto_game_unified.tools.measure_replay_vision <入口> --output <独立目录>` 执行。已移除的仅是本专项新增、无收益证据的实验开关和专属测试，基线原有夹具、复制隔离和匹配缓存测试不删。verify 真实重算逐字段或逐像素核验，reuse 才省略重复计算；独立视觉、安全、异常注入测试不受影响。普通匹配原缓存保持，前置匹配实验会改变实验内旧LRU访问序列，不能应用于依赖该序列的测试。严格结果限4096条/用例；其余图像缓存共用8MiB/512条有界实现，输出独立副本；解码实验仅在 load_template 调用栈、同线程且标准 imdecode 输入生效，会话级有界共享，仍读文件。直接 imread、非标准输入、其他线程、直接导入别名可能不在部分实验覆盖内。缓存预算仅有效载荷，不等于进程内存峰值。探针只观察真实计算，不参与正常执行。实验默认 off。

## 四、本机需要交付

- A4 已在本机执行，不重跑已完成A归因：基线、关闭工作集回收、64MiB缓存、关闭夹具缓存的同机配对，原始墙钟、工作集/提交峰值、CPU、缺页分类、命中/复制与节点/结果对照。组合试验按证据决定，不与云端不同机器混算。
- 从 A_attrib1 已有逐用例/函数/路线数据提取 imwrite、imdecode、load_template 热点，区分真实诊断、测试数据生成、回放证据读写。公共回放已隔离 Runtime._write_image；test_runtime、test_evidence_diagnostics、test_unicode_paths 有真实文件与逐像素验收。不全局mock、不降PNG品质、不省略失败证据或改变生成时序。没有逐项证据不修改该路径。
- 15例本机路径依赖须明确受版本控制的回归证据与可选现场证据。装备制作两例待原始现场图，不改变跳过或通过策略。
- 在单项云端筛选全部终止后，选择通过等价验证、有明确收益且复杂度合理的候选；本地隔离工作树使用 `measure_replay_vision --strict --paired --output <新目录>`（其他候选替换 --strict）执行一次verify和独立ABBA进程。验证失败立即停止该实验、不执行reuse；保留每轮日志/JUnit/内存、环境和配对摘要，新目录禁止覆盖旧证据。比较结果、原节点、动作/帧覆盖和失败传播。采用组合前重新测量，收益不可直接相加。严格结果扩大验证与预处理/前置匹配择优是当前首选。
- 最终候选以最新 main 为基线整合，确认无旧分层覆盖缺口、无新增跳过、生产差异符合约束，移除无收益实验与临时CI，按决策0016执行一次适用完整回归并记录本机性能。不声称当前专项达到600秒目标。

## 五、当前验证与限制

普通分支CI仅静态、编译、治理检查，不能当全量通过。前置匹配与解码提交静态检查曾报两处 B905；显式设置 zip(strict=True) 后 [静态复核通过](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48078888992)，最新收敛提交仍须复核。临时 replay-performance-screen 工作流仅该分支、工作流文件变更触发，各候选独立 job，失效不取消其他候选；原始日志、JUnit、可得的Windows进程指标保存到 artifact。恢复前的云端数据仅用于方向筛选。尚未取得本机A4或最终候选全量结果。合并前删除临时工作流与本交接单，保留现行有用契约及可核验的证据链接。

## 六、优先级调整：完整原子观测与A4

维护者提供本机A4同节点46用例单轮顺序对照：128MiB+修剪308.9s / WSET339.1MiB / commit661.6MiB；关修剪321.7s / 700.8 / 667.4；64MiB328.4s / 319.2 / 606.5；关缓存331.7s / 276.9 / 554.5。硬缺页占比<0.1%。保持默认128MiB与逐测修剪；不推断全量幅度，不为微小收益再重复A4。本地Agent已开始六文件B筛选，云端不重复同一组。

--native-atoms 针对 core.vision_session.VisionSession.read_native_atom 的完整观测结果（含三态、attempt、候选、分数、缩放、拒绝原因），仅在12个显式真实回放函数内安装，双端样本保持；跨用例8192条LRU只保存指纹、不可变结果和首见用例编号，不保留原图。原生画布、标准uint8 RGB、有限ROI、模板、模式、阈值、cardinality、fallback、后端与策略配置全部参与键，未知或异常不缓存。verify 逐次真实完整观测对比，reuse才省略整条原子计算；单独统计跨用例命中与真实重复计算耗时。首次/不同后端/不同内容/不同参数仍走原函数；独立识别、故障注入、缺证据及不在白名单的用例不接入。内存实际峰值以进程指标为准，条数限制不等于实际字节预算。当前仅候选，必须比较全量外推风险和本地B筛选后决定是否继续扩大；不叠加旧的前置匹配/严格复用缓存。

大头职责审计顺序按现有Run D热点（不是同次A_attrib1排序）：共享业务回放、其余路线回放、迷宫、支线、导航、接续契约、远征、宠物、主线、视觉一致性。先取得A_attrib1逐文件/节点独占时间，明确每节点的真实图像、状态转移、交易/安全义务及独立反例；只有证明重复职责并具备故障注入等价证据才替换，原始双端完整回放和真实视觉反例不缩短。
