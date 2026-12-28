# 研发测试性能

## 适用范围与运行入口

研发全量对照使用 `tools/research_full_tests.py`，独立于正式发布门禁。游戏生产行为不启用试验 resolver。独立研究插件在普通 pytest 中仍默认关闭；经逐次复验和同机计时确认的现役测试专用作用域另见下节。三个试验插件只复用已验证的精确视觉计算：普通源输入匹配、严格峰值证据、梯内共享变换。保留原 ROI、阈值、尺度尝试顺序、UNKNOWN、双峰、业务断言及观察器/故障替身保护。完整 fresh 验证绕过共享变换，不把重复结果当独立证明。

从包父目录运行，输出目录必须全新且在仓库外：

- 本机安全标定：`python -m auto_game_unified.tools.research_full_tests --profile local --calibrate --output local-calibration`。仅机器可用内存≥3GiB且CPU足够时标定双进程。
- 本机优化研发：`python -m auto_game_unified.tools.research_full_tests --local-run --optimized --output local-research`。默认单进程；追加本机同库存且合格的 `--plan local-calibration/plan-2.json` 后根据当时内存选择1或2进程。低内存拒绝启动或中止，不自动启用四进程，不在同一A/B对照中换配置。禁止本机多套全量同时执行。
- 云端四进程联合对照：GitHub Actions 的 `research-performance` 手动入口；使用完整串行参考，固定四进程分片，全关/全开ABBA及全量fresh验证。可从同环境合格的冻结计划继续登记插件对照；所有节点、各阶段报告、子测试身份、JUnit及跳过原因必须严格一致。插件真实命中必须非零，逐次复验不得遗漏。
- 正式验收仍执行 `python -m auto_game_unified.tools.check --full`，单进程单计算线程，目标360秒及实际pytest工作集峰值≤400MiB。正式PR及发布检查不由研发账本替代，遵循[0020](decisions/0020-cloud-regression.md)。

| 模式 | 阶段目标 | 挑战目标 | 运行护栏 |
|---|---:|---:|---|
| 云端4进程 | 360s | 300s | 4逻辑CPU，采样总RSS≤2048MiB，可用≥1024MiB |
| 本机2进程 | 600s | 450s | 启动可用≥3072MiB，采样RSS≤768MiB、private≤2048MiB、可用≥768MiB |
| 本机1进程 | 900s | 720s | 启动可用≥1024MiB，采样RSS≤512MiB、private≤1536MiB、可用≥768MiB |

采样RSS非实际瞬时高水位，预算只用于研发护栏。正式400MiB不可用每worker峰值或采样RSS替代；本机预算需实测，不能保证任何背景负载均可运行。冻结计划必须匹配本地/云端模式、完整文件库存、串行账本；不接受任意pytest筛选参数。重新标定适用于代码/库存/环境变化。三个独立研究插件仍显式启用，不能替代正式门禁或改变发布包逻辑。

## 已验证的现役测试专用精确复用

普通 pytest 仅在白名单中的真实原图回放测试中启用以下复用（`tests/scoped_vision_reuse.py`）。源图计算与铁匠匹配响应不能在同一节点叠加；直接识别算法单测、未验证文件及显式研究插件保持原样。生产运行不加载此配置、识别阈值及业务断言不变。

- 原始像素、ROI有效尺寸、模式、变换及OpenCV配置完全一致时，复用现有有界标量LRU中的真实匹配分数和坐标；不缓存业务决策，不额外保留全帧结果。限定迷宫、共享回放、导航、公共弹窗、骑士团捐赠、竞技场原图结算及少数逐节点验证的路线回放白名单。
- 铁匠两个已验证测试文件与共享回放中的双端挑战2节点中，单用例以内仅复用精确相同底层输入的 OpenCV 响应，保留16MiB容量/4MiB单条上限，各次返回独立可写副本。特殊参数或不支持的输入始终走真实原生调用；节点结束释放。
- `EPIC7_TEST_SCOPED_VISION_REUSE=off` 可做同代码全关对照，`verify` 对每次命中独立重算并要求分数/位置或响应像素逐字节一致；默认 `reuse` 只作用于上述白名单。`EPIC7_MATCH_CACHE=0` 也会关闭。研究插件明确启用时不叠加此白名单方案，避免污染研究基线。
- 四组同机ABBA与独立fresh依据：[源图扩围](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52240604545)，[铁匠实际联合](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52240758166)。各组独立收益不相加为全量节省。[剩余热点精确对照](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52267252100)仅采用明显受益的竞技场原图结算及骑士团两文件，宠物和首领队伍文件不整体启用；宠物独立实购回放2节点仅延续已经过真实原图回放验证的作用域。迷宫购买失败保留真实商店接力、购买/确认和不变货架安全回执，双端完整正例继续覆盖入场和收尾：[独立审计](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52244743073)。

装备制作不整理的显式参数契约与默认真实流程经[双端严格对照](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52246248064)确认：原 `test_craft_original_runs_from_lobby_through_receipt_and_returns[none-emulator/none-pc]` 两节点分别映射至保留的 `test_craft_equipment_default_ten_item_receipt_and_closeout[emulator/pc]` 完整真实回放，并统一保留独立 `test_craft_explicit_default_options_match_assembly`，核对完整clean选项、实际构造计划与两种公共弹窗偏好。出售、其他配置、异常及真实动作回执保持独立。该映射仅减少重复的全流程执行，不代表新增销售场景或削弱业务覆盖。

世界首领另一种终态（真实 0/2 与原 Back 回厅）通过[双端末战审计](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52266909050)从完整两战重复前段收敛为生产支持的真实 HOME 剩余一次接力、实际一战及相同资源结束。原 `test_world_boss_default_two_battle_receipts[emulator/pc]` 对应 `test_world_boss_resume_last_attempt_exhaustion_receipt[emulator/pc]`，末战动作、原图、真实0/2及宝箱判据、Back收尾保持；`test_world_boss_default_two_battles_receipt_and_closeout[emulator/pc]` 仍完整覆盖大厅进入、两战连续记账及不同的管理辅助队伍终态。四个独立节点数量不变。

## 正式四分片的耗时权重

分片清单附带每个测试文件的 setup/call/teardown 实测秒数（不重复计入嵌套子测试）、未采集耗时数和权重覆盖统计；这些诊断字段不参与四组通过清单、候选身份和环境指纹的验收。每次运行显示缺权重的文件及节点数量，缺项仍按既有规则估计，不遗漏测试。更新仓库权重种子时，仅采用同一提交、相同 Windows/Python/依赖环境、四组完整且无重复的实际耗时记录；未采集耗时或混合候选不得作为刷新依据。文件重构或库存显著变化时重新测量，日常不因个别测试波动自动覆盖种子。测量记录、权重更新与新分组全量验收应独立审阅；预计均衡不等于实测收益。

## 已核验的性能依据与未完成目标

以下为特定旧候选和环境的实测依据，不等于当前主线或本机验收。新主线含新增竞技场与多行候选逻辑，必须重新验证。

| 证据 | 同runner结果 | 结论 |
|---|---|---|
| [串行组合 48218168237](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48218168237) | 1115.619→893.405s，19.92%，352.633MiB；4410节点，1357子测试，350231次fresh一致 | 云端15分钟阶段达成 |
| [调度资格 48230513218](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48230513218) | 串行1133.521s、双进程614.307s、四进程458.607s；4391节点、14471报告、1357子测试全一致 | 云端2/4进程资格通过；本机尚未验证 |
| [四进程组合 48233446743](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/48233446743) | 578.074→454.336s，21.405%，候选采样总RSS697.098MiB；4420节点、14558报告、1357子测试全一致；346665次fresh一致 | 组合收益成立，仍差94.34s至360s，未达阶段目标 |

三项独立和组合收益不相加。四进程实测7分34秒仍须降低20.76%才到6分钟；旧候选文件加权模拟有重平衡空间，仅实际全开各worker耗时可用于新计划。正式单进程360s未达，本机双进程10分钟尚未验。未解决的测试性能事项见[Issue #129](https://github.com/Kangkangnice/epic7-arky-assistant/issues/129)。历史研究、原始报告与候选交接见对应Git分支及Actions，不把研究流水账维护在现行源码中。


### 迁移结束后的正常回归职责

每个路线在对应业务测试验证唯一的真实流程、后端差异、危险动作与回执；公共原图尺寸、物理输入、边界和独立通道由最小通用契约覆盖。原图迁移临时测试门禁不作为现役独立执行层；17项实际不同完整业务归还9条路线文件，不把移动测试算作性能节省。双端竞技场普通/快速列表4项与现有真实生产factory原图回放已逐动作、模板、帧、业务终态等价：[冷缓存证据](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52273935919)。成就同大厅2项迁移独有导航日志至较完整的生产factory测试，保留接力和独立奖励流程：[等价实测](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52273508694)。实际合并后性能以完整验收为准。

测试文件正式退出时，仅在有本次完整旧入口→现役见证映射且实际删除发生的变更中读取历史退役账，不将其作为日常选测规则；不完整、未知或没有实际更改接替测试的删除仍阻塞。正式送审仍要求完整回归。

四分片规划权重以最近一次完整正常 TestReport（9ca，52252544869）的逐文件实测为基础，已移出的业务节点按该次独立节点实测成本转给现役文件；这是当前候选调度初始权重，不等于移动后新文件的真实执行秒数。最终验收回收每文件实测后再更新，报告实际最大分片时间与单进程时间分别列示。

实际 `93041719` 定向[52279329137](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52279329137)：完整只收集7982节点；135相关测试和4子测试通过，其中81,331源图命中逐项独立重算、6,561铁匠响应逐字节独立重算，均无差异；另220正常选测/分片/治理测试及28子测试通过。该306.02秒包含故意逐命中独立重算，不能用作正常全量提速数据。

[逐ID收集审计52280943662](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52280943662) 在同一Windows runner仅收集 `d30a284d` 与 `93041719` 的完整库存，7993→7982，7956共同、37个原ID退役、26个现役接替ID。原37含迁移门禁33、成就重复2及两条旧CI选择断言；新26含17独立业务、7通用契约、2普通CI断言。所有具体ID严格符合预定变更台账，两个完整清单均无重复或未知遗漏。只收集不执行，非速度基准。

`93041719` 正式四组定向[52279290576](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52279290576) 全绿，聚合门禁实际确认6672唯一、无重复，6645通过、27普通节点跳过（另3子测试跳过）、1832子测试通过，零失败。此轮四机定向各482.20/550.06/664.06/710.35秒只是定向实际耗时，不与本机整套串行时间混比。后续独立Qt测试观测修复及文档更新后的最终提交仍需正式完整验收。
