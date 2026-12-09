---
route: 全量测试发布前性能优化
status: in-progress
owner: ChatGPT / 维护者
started: 2026-12-09
next_step: 第一批组合ABBA通过，本机5a38680全量待交付；本分支仅提取弹窗额外收益候选，待本机结论后决定增量验收，默认关闭。
---

# 交接单：发布前等价性能优化

本周目标优先争取900s以内、工作集不超过400MiB；720–600s为冲刺，不是承诺。正式全量门禁和长期研究仍按 [0016](../decisions/0016-test-regression-policy.md) 与 [研究文档PR #85](https://github.com/Kangkangnice/epic7-arky-assistant/pull/85)。候选以main 75fe24b为基准；旧试验分支不整体合并。当前仅实验，默认全部关闭。

## 一、实际证据及状态

维护者阶段三包101文件，99项manifest校验一致。基线9af43f4与main不是同一提交；无探针1257.561s，匹配与预处理56.07%、含OCR 67.26%。原始P2完整探针与基线4313通过/74跳过/1357子测试一致；P2有机器争用，不作墙钟基准。原始数据没有完整有序LRU访问/清空事件、逐档得分或精确OCR全像素键，不能离线声称容量收益、近失门等价或61s确定收益。2373次OCR分组、1041个降采样指纹，1332次疑似重复，其中shared_text._read_region 1331次。B06两个共享回放文件分别109371和73191次普通键计算、22973和12130次严格扫描、331和399次OCR；日常组合另4104次严格扫描。命中前成本、严格复用和OCR最优先，但目前作用范围只覆盖明确审阅的回放，不外推全量。

| 实验 | 固定提交 / 证据 | 状态及边界 |
| --- | --- | --- |
| 前置键、容量、组合 | [9b057e8](https://github.com/Kangkangnice/epic7-arky-assistant/commit/9b057e8e74e4e8af97379498dfa00299ca4d3997) / [screen](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48102573599) | 42通过/4跳过一致；off344.189s、verify363.113s、reuse316.997s（−7.90%，61274/61274验证一致）、capacity343.512s（−0.20%，同为14823未命中/167739命中）；末组超时取消，容量不采用 |
| OCR | [1043f3f](https://github.com/Kangkangnice/epic7-arky-assistant/commit/1043f3f1a94e5dcff168c6d5d2073b10c9705743) / [首轮](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48103383566) | 初版安全回归通过；验证计数修复后，以新轮为准 |
| 严格匹配 | [076d317](https://github.com/Kangkangnice/epic7-arky-assistant/commit/076d31763fc3fb16411bb6a94467716bc3672fa8) / [screen](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48105531132) | 44通过/4跳过一致；272.314→259.640s（−4.65%），7047/7047验证一致 |
| OCR收紧及全量工具 | [ac2881e](https://github.com/Kangkangnice/epic7-arky-assistant/commit/ac2881e52e90aecb2ca31c7a363cfaa2ededdb8b) / [OCR新轮](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48106169213) | 修正版42通过/4跳过一致，343.519→317.535s（−7.56%），1886/1886验证一致；集中安全15项通过 |
| 长期研究 | [#85](https://github.com/Kangkangnice/epic7-arky-assistant/pull/85) / [文档CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48103118990) | CI通过，维护者合并授权待定 |

## 二、改动边界

- core/matcher.py：仅增加显式ContextVar实验键解析器，缺省不安装、生产MATCH_CACHE_ENABLED=False。保留_note_match_entry及原LRU唯一结果来源、容量、清空与淘汰；非raw已测原始键映射可跳过prepare与第二次指纹；实际LRU未命中仍走原路径。不是生产算法变更，但属于core改动，最终须适用全量和独立评审。
- tests/prepared_keys.py、conftest：显式EPIC7_RELEASE_PERF，off/verify/reuse。共享明确回放节点名单；前置映射扩大到两份共享回放及日常组合，扩大范围须经过新组合verify。原2万条LRU容量不变，移除5万条试验与计数Ledger；旧记录由Git及CI保留。
- tests/literal_reuse_screen.py：仅两份共享回放的明确正常业务函数。512条正向有限结果，无原图；完整原始字节SHA256、形状、倍率、真实引擎身份与OpenCV配置；复制坐标，保留异常与空结果的原路径。空结果仍可能由原48条LRU缓存（不是新层缓存）。跨未审核用例清空扩展层，不改变原LRU。verify重算真实推理并比较原LRU，二者均一致才计verified；上游可能捕获异常，必须检查hits==verified且>0。
- tests/strict_reuse_screen.py：两份共享回放及日常组合的明确节点；每用例最多4096条完整CandidateScan，原生几何、ROI和模板完整内容指纹、尺度、阈值、口径、后端与预处理/原生函数身份。保留双峰拒绝、坐标和分数；无效/未知不缓存，独立视觉和故障用例不安装。直接导入别名可能不经过模块包装；所选回放没有显式匹配观察账本，未来扩大须重审调用方。
- tools/measure_release_performance.py：沿用check.py全量文件选集、单独pytest进程、原128MiB夹具缓存及逐测修剪；显式选择独立已验证候选，记录Git、依赖、命令口径、墙钟、JUnit多重结果、跳过理由、子测试数、WSET/commit/CPU/缺页。两插件在基线及候选均加载；其提前导入和统计开销属于实验口径，不能替代正式门禁。未修改原回放或测试选择。

## 三、下一步和验收

1. 查全部screen的实际日志、JUnit、进程指标，不仅看绿色结论。逐项核对退出0、节点一致、verify的hits/known==verified且>0。若某轮超时/失败，定位到具体步骤；不得当作性能通过。没有收益/超400MiB/等价失败的候选删除，不再增加小缓存。
2. 三项独立screen正收益、真实复验一致；容量单项没有实质收益，淘汰。组合ABBA先verify扩大后的前置范围及三项交互，再执行off/reuse/reuse/off，核对完整节点与验证计数、候选工作集。三项单独收益不能相加或外推全量；不同runner秒数不横向比较。
3. 当前屏幕范围不是全量；在正向筛选后选择有效组合。下面是**组合screen通过后才使用**的示例，未通过的旗标必须去掉；--match仅reuse或off。先一对，收益或顺序不稳定时才加--abba，不盲目重跑。保持电脑独占、不要同时实跑游戏和另一个pytest。

从仓库父目录、用同一个项目Python运行（输出目录在仓库外，必须空或新建）：

```powershell
python -m auto_game_unified.tools.measure_release_performance --match reuse --literal --strict --output ../release-perf-pair
```

只取通过screen的候选。工具将产生environment.json、dependencies.txt、各轮log、JUnit、metrics和summary.json；比较失败即停止；全量对照工具将无正向净收益或候选工作集超400MiB判为非零退出，仍写入summary.json。900s试验目标单独记录，不修改正式门禁。需另外对比新增候选之外的原始节点与最新main（不能用9af43f4旧节点数硬套）；子测试数一致不等于逐条断言证明。900秒为本周试验目标，不能把15分钟当作已经达到、或用它替代现行check.py的正式目标。若达不到，不削覆盖/阈值/PC兜底。 
4. 收敛时将有效实现提取为最小且可逆的正式候选；移除临时workflow、opt-in探针与WIP、无效候选，核对正式默认测试执行路径及所有独立安全回归。候选共用名单已独立于OCR插件，按实际取舍保留。按0016最终PR全量与视觉专项，未过门禁不得合并。无授权不合并main或发布。

## 四、已排除及未解决事项

A4保留128MiB与逐测修剪；不恢复缩放、只读夹具、流式哈希、完整原子观测等无明显收益方向。生产PC多尺度近失门、大ROI、OCR倍率、后端默认值及测试职责重构，本周不动。没有逐档分数，不能完成近失门离线反事实，不另跑无授权全量深探针。#77素材与#83双端正确性分别保留审计，不与提速捆绑。

本机独占验收不可由云端代替；原始账本与本地测量环境不同。独立screen已取得方向收益，当前只做组合与范围复验，不新增优化方向，不为了“继续”堆代码。正式放行前需人工核对当前main变化及合并授权。

## 五、弹窗增量独立候选

从固定第一批5a38680派生，**不移动本机测试分支**。第一批组合ABBA 325.916→255.589s（−21.58%）；真实验证110557前置、7047严格、1886 OCR；44通过4跳过一致。第一批本机全量尚无报告。第二批弹窗完整阶梯在已有组合上236.247→223.303s（−5.48%，12.943s），7791次复验一致，42通过4跳过；[原始日志](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48187785798/job/147907313205)。仅提取原弹窗插件与安全回归，限制到已实际筛选的两份共享回放，不扩至日常组合；不带入迷宫/导航/骑士团负收益扩围、ROI标定工具和实验工作流。近失门只是原记录，绝不实际启用。

新增测量参数 --incremental-popup：两个臂均启用第一批三个候选，仅候选臂再启用弹窗完整阶梯；相同提交、相同全量节点与依赖，保存明确baseline/candidate配置。另可用 --match reuse --literal --strict --popup 做全关闭至四项的对照。不要立即重跑本机，先收第一批结果、核实峰值commit、实际收益和适用范围。若值得进一步验证，优先以小样本增量重复对照，最终必要时使用以下独占本机命令（并非当前立即执行指令）：

```powershell
python -m auto_game_unified.tools.measure_release_performance --incremental-popup --output ../release-perf-popup-increment
```

本分支仅候选，新增测试与工具仍需独立安全检查，未完成最终全量或正式收敛。不合并main，不改生产阈值/业务/默认或正式门禁。临时历史/热点分支与证据保留，正式合并前再清理。
