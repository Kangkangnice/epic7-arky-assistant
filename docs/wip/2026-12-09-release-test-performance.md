---
route: 全量测试发布前性能优化
status: in-progress
owner: ChatGPT / 维护者
started: 2026-12-09
next_step: 核对三组独立screen的实际完整日志，淘汰低收益与未通过候选，再用同提交全量配对工具验收；不在实验结果缺失时默认开启。
---

# 交接单：发布前等价性能优化

本周目标优先争取900s以内、工作集不超过400MiB；720–600s为冲刺，不是承诺。正式全量门禁和长期研究仍按 [0016](../decisions/0016-test-regression-policy.md) 与 [研究文档PR #85](https://github.com/Kangkangnice/epic7-arky-assistant/pull/85)。候选以main 75fe24b为基准；旧试验分支不整体合并。当前仅实验，默认全部关闭。

## 一、实际证据及状态

维护者阶段三包101文件，99项manifest校验一致。基线9af43f4与main不是同一提交；无探针1257.561s，匹配与预处理56.07%、含OCR 67.26%。原始P2完整探针与基线4313通过/74跳过/1357子测试一致；P2有机器争用，不作墙钟基准。原始数据没有完整有序LRU访问/清空事件、逐档得分或精确OCR全像素键，不能离线声称容量收益、近失门等价或61s确定收益。2373次OCR分组、1041个降采样指纹，1332次疑似重复，其中shared_text._read_region 1331次。B06两个共享回放文件分别109371和73191次普通键计算、22973和12130次严格扫描、331和399次OCR；日常组合另4104次严格扫描。命中前成本、严格复用和OCR最优先，但目前作用范围只覆盖明确审阅的回放，不外推全量。

| 实验 | 固定提交 / 证据 | 状态及边界 |
| --- | --- | --- |
| 前置键、容量、组合 | [9b057e8](https://github.com/Kangkangnice/epic7-arky-assistant/commit/9b057e8e74e4e8af97379498dfa00299ca4d3997) / [screen](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48102573599) | 原matcher及新增安全回归通过；5组完整性能数据待最终日志 |
| OCR | [1043f3f](https://github.com/Kangkangnice/epic7-arky-assistant/commit/1043f3f1a94e5dcff168c6d5d2073b10c9705743) / [首轮](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48103383566) | 初版安全回归通过；验证计数修复后，以新轮为准 |
| 严格匹配 | [076d317](https://github.com/Kangkangnice/epic7-arky-assistant/commit/076d31763fc3fb16411bb6a94467716bc3672fa8) / [screen](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48105531132) | 静态治理通过，真实回放待验 |
| OCR收紧及全量工具 | [ac2881e](https://github.com/Kangkangnice/epic7-arky-assistant/commit/ac2881e52e90aecb2ca31c7a363cfaa2ededdb8b) / [OCR新轮](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48106169213) | 旧轮不作最终验证；新轮必须先verify全命中一致 |
| 长期研究 | [#85](https://github.com/Kangkangnice/epic7-arky-assistant/pull/85) / [文档CI](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48103118990) | CI通过，维护者合并授权待定 |

## 二、改动边界

- core/matcher.py：仅增加显式ContextVar实验键解析器，缺省不安装、生产MATCH_CACHE_ENABLED=False。保留_note_match_entry及原LRU唯一结果来源、容量、清空与淘汰；非raw已测原始键映射可跳过prepare与第二次指纹；实际LRU未命中仍走原路径。不是生产算法变更，但属于core改动，最终须适用全量和独立评审。
- tests/prepared_keys.py、conftest：显式EPIC7_RELEASE_PERF，off/verify/reuse/capacity/combined；只在第一份共享回放11个明确函数安装前置映射（22节点），容量模式单独将原LRU 2万试为5万。计数Ledger只在非off模式使用，其开销纳入候选时间，不能把其统计差作为精确净收益。容量实验不是原始访问序列模拟；不得把所有差异归因淘汰。
- tests/literal_reuse_screen.py：仅两份共享回放的明确正常业务函数。512条正向有限结果，无原图；完整原始字节SHA256、形状、倍率、真实引擎身份与OpenCV配置；复制坐标，保留异常与空结果的原路径。空结果仍可能由原48条LRU缓存（不是新层缓存）。跨未审核用例清空扩展层，不改变原LRU。verify重算真实推理并比较原LRU，二者均一致才计verified；上游可能捕获异常，必须检查hits==verified且>0。
- tests/strict_reuse_screen.py：两份共享回放及日常组合的明确节点；每用例最多4096条完整CandidateScan，原生几何、ROI和模板完整内容指纹、尺度、阈值、口径、后端与预处理/原生函数身份。保留双峰拒绝、坐标和分数；无效/未知不缓存，独立视觉和故障用例不安装。直接导入别名可能不经过模块包装；所选回放没有显式匹配观察账本，未来扩大须重审调用方。
- tools/measure_release_performance.py：沿用check.py全量文件选集、单独pytest进程、原128MiB夹具缓存及逐测修剪；显式选择独立已验证候选，记录Git、依赖、命令口径、墙钟、JUnit多重结果、跳过理由、子测试数、WSET/commit/CPU/缺页。两插件在基线及候选均加载；其提前导入和统计开销属于实验口径，不能替代正式门禁。未修改原回放或测试选择。

## 三、下一步和验收

1. 查全部screen的实际日志、JUnit、进程指标，不仅看绿色结论。逐项核对退出0、节点一致、verify的hits/known==verified且>0。若某轮超时/失败，定位到具体步骤；不得当作性能通过。没有收益/超400MiB/等价失败的候选删除，不再增加小缓存。
2. 前置和容量的单项及组合必须分别比较；原键映射可能多付raw哈希，候选收益以墙钟为准。OCR旧轮只参考，修正版才可放行。严格缓存和前置缓存可能重叠，不相加。容量增长需核对原LRU clear/evict计数和内存。所有净收益以同机配对为准。
3. 当前屏幕范围不是全量；在正向筛选后选择有效组合。下面是**所有候选均通过独立screen才使用**的示例，未通过的旗标必须去掉；--match可选reuse、capacity、combined或off。先一对，收益或顺序不稳定时才加--abba，不盲目重跑。保持电脑独占、不要同时实跑游戏和另一个pytest。

从仓库父目录、用同一个项目Python运行（输出目录在仓库外，必须空或新建）：

```powershell
python -m auto_game_unified.tools.measure_release_performance --match combined --literal --strict --output ../release-perf-pair
```

只取通过screen的候选。工具将产生environment.json、dependencies.txt、各轮log、JUnit、metrics和summary.json；比较失败即停止。需另外对比新增候选之外的原始节点与最新main（不能用9af43f4旧节点数硬套）；子测试数一致不等于逐条断言证明。900秒为本周试验目标，不能把15分钟当作已经达到、或用它替代现行check.py的正式目标。若达不到，不削覆盖/阈值/PC兜底。 
4. 收敛时将有效实现提取为最小且可逆的正式候选；移除临时workflow、opt-in探针与WIP、无效候选，核对正式默认测试执行路径及所有独立安全回归。若保留严格但舍弃literal，先移出共用REMAINING名单，避免候选相互依赖。按0016最终PR全量与视觉专项，未过门禁不得合并。无授权不合并main或发布。

## 四、已排除及未解决事项

A4保留128MiB与逐测修剪；不恢复缩放、只读夹具、流式哈希、完整原子观测等无明显收益方向。生产PC多尺度近失门、大ROI、OCR倍率、后端默认值及测试职责重构，本周不动。没有逐档分数，不能完成近失门离线反事实，不另跑无授权全量深探针。#77素材与#83双端正确性分别保留审计，不与提速捆绑。

本机独占验收不可由云端代替；原始账本与本地测量环境不同。未取得实际screen净收益前停止新增优化候选，不为了“继续”堆代码。正式放行前需人工核对当前main变化及合并授权。
