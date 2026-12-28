# #129 第二阶段架构成本审计：为什么还剩7982项，是否值得保留，能否再省10分钟
日期：2026-12-28；冻结已正式验收的 `b7323610944589b5e88d8a624a11bb928716f31f`。本轮**只读取Git及已存在的真实历史/正式测试工件，不执行pytest、不改生产行为、不改候选/main**。

## 一、结论

1. 以前的4,401项，现在的7,982项，**不是新增3,581种用户业务**。两套实际库存逐ID比较，4,048共同、3,934新ID、353旧ID不再出现，净增3,581。源代码AST的test定义3,772→5,139（+1,367），参数化定义170→656（+486）；装饰器179→786（+607）。测试函数定义、参数化、换素材、ID改名共同把节点数展开。
2. #174迁移合并一个提交就带来**目前仍存在的1,115个新增ID**。自动按Git提交标题归类后迁移/原图1,672项；人工核实#273的288项也属于171-integrated迁移，因此明确的迁移相关来源至少**1,960/3,934（49.8%）**。但“迁移创建”不等于“全部可删”：现在的物理坐标、被遮挡保护、异常回执等真实原图契约必须独立判断；临时兼容和旧门禁已退出，不代表所有当时创建的业务测试自动退出。
3. 最重的是实际重复识别、业务整链和真实适配；最容易看见的新增数量却可能很便宜，例如选测CI自身150例，在旧一次同机报告中仅4.49秒。单纯减少测试编号、移动文件、更名或把150例改成一个循环不是提速。
4. **没有核实出额外10分钟单进程净节省可安全落地的方案。** 对750组参数完全相同而仅backend不同的匹配节点，甚至不合规地每对都删较慢后端，旧同机数据的虚拟上限也仅555.28秒；真正可以删除的只会是严格证明无独立风险的子集。下一阶段若目标是用户本机20多分钟的墙钟，在保留全覆盖的前提下，优先独立验证2-worker资格，不能宣传实验未完成的速度。

## 二、完全可查的库存来源账

- [现役正式全量52283442212](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52283442212)：7982唯一，无漏无重，零失败。
- [静态完整账本52288374697](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52288374697)：逐1,323个Git AST文件快照、172个第一父链提交，只读取5a、414e、9ef、9ca正常TestReport与b732四组manifest。其[完整工件18047920578](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52288374697/artifacts/18047920578) 含全部3,934新ID、对应函数、当前来源提交、参数签名、静态调用和353消失ID，不是抽样结论。现役四组manifest有每文件耗时和全部ID，**没有b732逐节点精确秒数**；本文节点时间来自已实测9ca同一Windows串行报告，当前按文件时间来自b732真实四组，不混作同机A/B。
- [配对上界52289597095](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52289597095) / [精确ledger 18048271625](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52289597095/artifacts/18048271625)，同样不执行pytest。
- [历史耗时因果及退役报告](https://github.com/Kangkangnice/epic7-arky-assistant/blob/aa053b7446e38069653cd88acb13a9c2befcab72/research/issue129/git_causal_audit_and_exit_plan.md) 解释同机14:32→36:26、用户机默认门禁13:27、完整至少51:07，但本机没有最终50–60分钟完整精确记录。

### 3,934 新ID的静态类型（互斥、非必要性判定）
| 类型 | 节点数 | 含义 |
|---|---:|---|
| 原5a中不存在同位置同函数名的现役定义 |3865|新函数名/路径下的具体pytest节点；旧测试被改名、搬移、重写也可能落入此类，不代表3865新函数或3865种需求|
| 同函数但参数或ID扩展 |61|参数签名或fixture发生变化，应核对真实独立风险，不默认都是新增场景|
| 同函数ID替换 |3|同函数的参数ID变更，不等于业务增长|
| 可证明旧AST函数体完全相同、改名或移位 |5|直接证据显示测试体未变，不能当成新业务|
| **合计** |**3934**|另353旧ID从当前库存消失；共同4048|

### 按Git提交来源分类（第一次进入第一父链的可见定义/最近参数签名变更）
| 自动标签 | 数量 | 注意 |
|---|---:|---|
| 迁移/原图 |1672|按提交标题标记；不等于可删|
| 修复/安全 |849|其中#273 171-integrated的288项实际属迁移；其余必须对照真实bug和独立风险|
| 功能/兼容 |560|含非路线产品功能和设备支持|
| 重构 |208|不能把重构当新增业务必要性|
| CI/治理 |155|选测、拒绝、证据工具规范，不是游戏路线|
| 其他未明 |484|不能未经人工核查自动认为必要|
| 动态/原始来源未知 |6|当前参数签名不足以归因|
| **合计** |**3934**|人工修正#273后至少1960项有明确迁移相关来源|

以下提交是**第一父链进入现役树时的归因**，合并提交内部多个细小提交见上轮Git报告；不是把每个节点“最初写下的时刻”凭空定位为合并时刻。

| Git提交 | 标题及时间 | b732仍在的新ID |
|---|---|---:|
| `02cd8bd9` | 2026-12-19 Merge pull request #174 from Kangkangnice/refactor/171-legacy-frame-geometry | 1115 |
| `8113ff4e` | 2026-12-27 Retire compatibility canvas from runtime and native evidence flow | 305 |
| `9221717d` | 2026-12-25 Merge pull request #273 from Kangkangnice/fix/171-integrated | 288 |
| `15171cc0` | 2026-12-23 [166] 秘密商店双端提速、接力与专用契约隔离 (#232) | 152 |
| `72c00168` | 2026-12-14 feat(blacksmith): 新增单独路线「铁匠之路」及双端识别与重试支持 (#153) | 140 |
| `74728a15` | 2026-12-27 Unify native regression inputs and remaining route safety contracts | 93 |
| `0716037a` | 2026-12-27 merge: 同步官方 main 到 #129 原图迁移专项 | 91 |
| `1502c5bb` | 2026-12-10 Merge pull request #105 from Kangkangnice/feat/environment-compatibility | 76 |
| `58c768f6` | 2026-12-15 feat(update): v0.1.6 免安装包一键更新候选 (#162) | 63 |
| `0dfe1075` | 2026-12-11 Merge pull request #110 from Kangkangnice/refactor/logging-governance | 60 |
| `344e4b01` | 2026-12-09 Merge pull request #87 from Kangkangnice/feat/arena-quick-battle-row-identity-20261209 | 55 |
| `072f971f` | 2026-12-27 Close ordinary original-frame regression gaps and strengthen native evidence contracts | 50 |
| `63969960` | 2026-12-26 refactor(#171) 原图区域去补边，校准双端商店、导航和战斗落点 (#289) | 46 |
| `aef1fcff` | 2026-12-15 feat(report): 统一 22 条路线面向玩家的运行结果 (#158) | 43 |
| `44f2e9e0` | 2026-12-20 feat(pc): 窗口化自动适配与退出恢复 (#195) | 40 |
| `31b1d107` | 2026-12-10 Merge pull request #108 from Kangkangnice/refactor/action-execution-contract | 39 |
| `e4ff029e` | 2026-12-27 refactor: native popup guard secret shop and moonlight evidence checkpoints | 39 |
| `72c01ed1` | 2026-12-26 fix(emulator): 统一 ADB 动态端口与运行实例发现 (#285) | 38 |
| `2a8a60ac` | 2026-12-27 Continue native-only home, synthesis and story migration | 38 |
| `ff5a80ef` | 2026-12-09 Merge pull request #91 from Kangkangnice/chore/test-performance-main-integration | 38 |
| `cc5aa62e` | 2026-12-10 Merge pull request #106 from Kangkangnice/feat/20261210-public-retry-and-quick-result | 34 |
| `02eafd3c` | 2026-12-13 ci(test): 开发分支云端定向，正式送审按实际影响核验全量 (#125) | 34 |

### 用户问“以前为什么没有、现在为什么要”：按实际职责回答

- **原图迁移/兼容的新增验证（至少1960个来源ID）**：以前单一画布、直接输入和单一模板回放，没有要求对原始物理坐标、PC/ADB目标绑定、错误方向、读图边界进行第二套完整样板；#174等迁移临时把原图入口、双帧对照、正式默认门禁和各路线判据分别扩写。现在兼容结束后，旧/新接口对照、重复默认/显式全流程不应长期保留；阶段4已退出临时门禁并保留17独立交易/业务回放。然而，当前真实输入不能再点错窗体、不能把局部图当全屏、不能错误授权开战、不能丢已提交回执，这些不因迁移结束而失去价值。要把它们各归自己的真实风险，而非继续每条风险都重复全链。
- **真正新能力/真实故障**：铁匠之路#153真实新路线140个现役新ID；#105环境兼容76、PC窗口自动适配/恢复#195 40、#285 ADB动态端口38、#266国际服模板兼容33、#162一键更新63。旧版本确实没有这些能力或没有发现相应故障。有真实生产差异才新增独立风险用例。比如#215迷宫地图身份/#254地图滚动错位属于现实故障，不可直接退役其反例；但不能为了一个“错误地图禁止点传送”重复所有购买、退出和回厅业务。
- **已有功能但新增回归**：#232秘密商店152新ID、#87竞技场快战行身份55、#110日志治理60等，并不是路线增加。分别核查真实bug是否新增独立状态/交易保护，或只是同一真实页面、同一程序入口、多种标签组合重复执行。对确切风险保留最小证明，旧有行为用同一真实回放证明。
- **测试治理/诊断不是路线功能**：CI选测自身检查例如 `test_cloud_scope.py` 150节点、旧同机实际约4.49s，检查Fixture消费者、路径未知必须拒绝、定向不应偷偷扩大/漏选。过去没有当前CI选测体系，就不需要验证这些规则；现在规则确实存在，至少应覆盖实际独立规则。但不能为每个文件/参数组合无必要复制测试，也不能只把多个例合成循环少报几百个node而宣称速度改善。
- **无法证明理由的484+6项及混合类**：标记为待审核；实际迁移/修复标题也不是自动保留票。根据当前用例是否真正触及不同生产条件、真实风险、或独立输入/回执做判决。若相同真实场景和调用参数已被另一测试完整覆盖，迁移承载断言后退役一份；若无证据，不能直接删除。

### 新ID数量最大的实际文件（不是最耗时的文件）
旧同机新增秒只计仍能精确匹配此前9ca节点的报告时间；b732文件秒包含该文件所有现役用例、来自四机不同runner。

| 当前测试文件 | 旧→现节点 | 新ID | 消失ID | 9ca可归属新增秒 | b732文件实测秒 |
|---|---:|---:|---:|---:|---:|
| `test_cloud_scope.py` | 0→150 | 150 | 0 | 4.49 | 5.27 |
| `test_content_target.py` | 0→142 | 142 | 0 | 35.59 | 50.36 |
| `test_default_input_guards.py` | 0→112 | 112 | 0 | 9.24 | 15.21 |
| `test_frame_geometry_check.py` | 0→106 | 106 | 0 | 14.26 | 16.95 |
| `test_navigation.py` | 154→252 | 102 | 4 | 21.01 | 90.36 |
| `test_shop_refresh_runner.py` | 44→131 | 96 | 9 | 5.50 | 8.42 |
| `test_shared_pc_business_replay.py` | 24→101 | 87 | 10 | 185.17 | 318.49 |
| `test_epic7_blacksmith.py` | 0→85 | 85 | 0 | 7.21 | 9.83 |
| `test_labyrinth_stone.py` | 106→181 | 82 | 7 | 34.20 | 163.15 |
| `test_desktop_preflight.py` | 18→97 | 80 | 1 | 1.77 | 2.81 |
| `test_arena_raw_settlement_slice.py` | 0→79 | 79 | 0 | 47.37 | 52.39 |
| `test_hero_synthesis.py` | 231→301 | 76 | 6 | 5.72 | 52.21 |
| `test_shop_shelf_review.py` | 0→76 | 76 | 0 | 18.47 | 27.01 |
| `test_pc_window_fit.py` | 0→71 | 71 | 0 | 7.08 | 8.49 |
| `test_update_install.py` | 0→69 | 69 | 0 | 0.40 | 0.70 |
| `test_sanctuary_home_content.py` | 0→64 | 64 | 0 | 9.48 | 13.48 |
| `test_navigation_lobby_content_anchors.py` | 0→63 | 63 | 0 | 16.69 | 20.23 |
| `test_emulator_adb.py` | 27→84 | 61 | 4 | 2.56 | 4.27 |
| `test_daily_tasks.py` | 124→168 | 57 | 13 | 0.16 | 0.99 |
| `test_frame_geometry.py` | 0→56 | 56 | 0 | 0.37 | 0.57 |

**重点：** content_target 142项对应真实PC Win32窗口绑定、ADB设备/运输绑定、过期帧/复用句柄/遮挡/权限拒绝；default_input 112项是当前通用物理输入安全，其中很多参数扩展只有零点几秒；导航102新增测试是旧大厅/活动/回厅页面判据，不是102条新路线；共享业务87新ID却占旧同机185.17秒，是比CI 150项更值得做结构收敛的对象。

## 三、哪些可以合并，哪些必须保留：可执行的真实测试分层

治理原则：每种后端保留最小真正跨窗口、从起点到回执到收尾的端到端样板；每个危险动作/失败条件保留真实图像和结果。通用页判据、真实接力探针、后端输入授权与具体业务决策分别证明；同一消费者同一画面同一真实输入的返回值不再人为调用多次。对测试分层的改动不改识别阈值、不伪造图片、不修改产品状态机，不用跳过或mock业务成功代替真实回执。

### 具体代码审计

| 例子 | 过去为何没有、现在是否应有 | 实施建议 |
|---|---|---|
| 世界首领 `test_every_business_page_is_a_resume_point` | 5a已有22例；b732 23例因新增`group`参数并复用一张真实竞技场战斗图，22个旧参数ID全部变了。不是23条新风险，实际多1个共享战斗见证。 | 保留每个真实接力页验收；将同一文件 `test_only_the_navigation_and_home_pages_carry_an_entry` 再次遍历相同夹具的entry断言移进现役测试同一真实调用。不同骑士团入口、局内证据仍保留。 |
| 竞技场 `test_arena_quick_switch_and_battle_authorization` | 旧2端×3落点=6，后变2端×3落点×2真实battle_witness=12。代码只在landing=battle时实际消费battle_witness；模拟器normal/late-confirm的两个witness实际帧序列、结算结果均相同。PC两个witness在后续对应不同胜负图，不能直接合并。 | 两个模拟器笛卡尔积重复是明确候选，先用真实capture/action轨迹证明再删；保留战前授权、普通/直进、晚弹窗、胜负真实分支。 |
| 每日编排 `test_real_daily_combo_waits_for_lobby_before_next_route` | 旧2端→现在6，on、off、错误尺寸段间probe×两端。on双端真实完整21.81s；另四节点15.65s，重复完整成就/圣域前置。提醒开关和段间非法画面禁止下一路线是实际独立风险，但不要求每次重跑相同领取动作。 | 保留on真实端到端；off用实际编排入口验证禁巡检，非法尺寸用真实Runtime段间probe和禁止下一路线的实际调用。用 canonical 完整链提供真实前置契约，明确短链单测不冒充全业务成功。 **15.65s是现有四节点总成本上限，不等于实际净省。** |
| 竞技场12个普通/快速list/team/receipt真实全过程 | 当前41.98s；team四节点合计13.40s，其中部分前置与从list完整开始的共同后缀重叠；receipt接力和未发起战斗的记账不同。 | 普通/快速list双端完整保留；只考虑将team接力移到真实支线界面验证首次进入共用状态、已发生动作和真实后续接管，不删独立receipt；未授权购买/开战另保留。 |
| 迷宫team、错误地图 | team双端29.53s，错误地图8节点16.46s，其中从lobby进的4节点13.04s。#215真实“错误地图也会买/退出”的风险不能删。 | 保留已有从大厅完整正例、真假地图的真实标题证据与禁止购买/错误动作；研究入口到真实地图落点后由同生产契约继续，不在每个地图负例重复完整前置，不能把错误地图场景替换成假图。 |
| 纯视觉双端parity (8路线×最多12帧) | 旧版已有，当前25.95s；测试只断言 `PC页名 == 模拟器页名`，两端同样错也会通过，夹具按文件名排序截取。这是相对弱的重复护栏，不是新增真实风险。 | 把实际选中图与各路线独立的冻结页/动作预期逐图核对；覆盖不足的真实正/负例归路线判据。两端共享证据保留必要的fallback差异，确认覆盖后退役弱相等扫描，不能未核对全图就删。 |
| 公共接力注册probe 14路线27.11s | `modes._resume_probe`确实解决过“找到了页面但没拨状态机”的真实故障。该共用包装会调用路线自己的`detect_resume_point`再执行`resume_from`；各路线现有回放常再次直接跑同一detect。 | 将原来独立页面/状态/entry的路线测试改为实际调用已注册的probe，透明观察真实resume_from参数/状态更新，同时保留`__wrapped__`注册正确的断言和互斥接力协议，一个调用保留原判断与实际接线。不同后端、真实状态、不可逆操作独立保留。 |
| 世界首领34真图×双端判据33.88s + team24项8.08s | 产品 `WorldBossStateMachine.next_action` 在正常分支内部即调用`observe_page`，测试先独立调`observe_page`再调用实际next_action；team专项与34图有同一实际fixture、同backend、同判据的重叠。 | 透明记录真实next_action内部页面结果并与冻结预期比较，只有遇到真实早返回不发生observe时才独立观察；把重叠team帧上的独有物理ROI/配置布尔/错误尺寸断言合入相同实际读图，不以缓存结果冒充新的独立风险。 |
| input reviewer + CLI / 双帧检查 | content_target `test_reviewed_pair_uses_exact_backend_or_sends_nothing`16节点18.67s，allow、intervening capture、target changed、aged使用相同真实source review，后3者主要是运输/权限在review返回后的失效。 frame_geometry_pair、frame_geometry_check、lobby_battle_acceptance、battle_return_probe又有共用原图导航读数。 | 保留每端至少一套真实视觉→绑定→输入→真实到达组合，并保留遮挡/未知/教程负例。纯运输失效单测在真实捕获/真实window权限API上用明确的确定性review边界，验证已改变的PID/transport/过期票绝不发送操作，不再为每种后端错误全套重复识别；CLI保留真实烟测与独立参数/权限合同。不能把伪造review称为视觉验证。 |

上述结构候选的实际已测节点成本池不是可直接节省量。仅已有证据可定位的每日15.65、竞技场team13.40、迷宫team29.53及lobby地图负例13.04、骑士团较短另一完整链19.20、刷书签top/bottom约6.04、塔一套manual/fast约11、宠物另一条 no-buy 9.83，合计约118秒，是这些完整节点若变为零耗时的**宽松上界**；保留真实短契约后的节省必然更小，不可把118秒加上其他重叠样本直接报为最终收益。纯视觉和输入工具层同理：只有逐图/逐入口证明确实相同且保留原独立风险后才能收敛。

## 四、真正的10分钟证据边界

### 现役成本分布（b732 四机各自的真实正常报告累计，只用于定位热点）

实际每文件TestReport合计2662.05秒，前5文件756.50秒、前10文件1034.10秒、前25文件1644.26秒（约61.8%）。不是同一台机器串行墙钟。在此前完整9ca同机串行，前25文件合计1377.57秒；要单靠这些文件获得600秒额外节省，就要削减其中约43.56%现有计算成本。没有真实等价审计支撑如此大的安全删减。

| 文件 | 当前节点 | b732四组真实文件秒 |
|---|---:|---:|
| `test_shared_pc_business_replay.py` | 101 | 318.49 |
| `test_labyrinth_stone.py` | 181 | 163.15 |
| `test_knights_donation.py` | 93 | 92.83 |
| `test_shared_pc_remaining_routes.py` | 23 | 91.67 |
| `test_navigation.py` | 252 | 90.36 |
| `test_navigation_original_regions.py` | 16 | 58.17 |
| `test_pet_adoption.py` | 99 | 57.95 |
| `test_global_popup_original_contracts.py` | 3 | 56.87 |
| `test_arena_raw_settlement_slice.py` | 79 | 52.39 |
| `test_hero_synthesis.py` | 301 | 52.21 |
| `test_content_target.py` | 142 | 50.36 |
| `test_battle_return_probe.py` | 16 | 49.48 |
| `test_world_boss_content_team.py` | 29 | 49.15 |
| `test_blacksmith_runner.py` | 49 | 48.58 |
| `test_home_bound_adb.py` | 8 | 41.95 |
| `test_v65_desktop_window.py` | 81 | 41.14 |
| `test_shared_pc_scenarios.py` | 14 | 40.84 |
| `test_shared_pc_daily_combo.py` | 8 | 39.30 |
| `test_epic7_craft_equipment.py` | 31 | 36.46 |
| `test_resume_contracts.py` | 43 | 36.30 |
| `test_epic7_story.py` | 60 | 35.98 |
| `test_world_boss_resume.py` | 49 | 35.89 |
| `test_epic7_side_story.py` | 49 | 35.47 |
| `test_frame_geometry_pair.py` | 42 | 35.17 |
| `test_story_runner.py` | 17 | 34.10 |

### 全库存后端参数配对上界
按实际b732 node ID，其他参数完全相同、仅独立 `pc/emulator` token不同，找到760对；其中750对可以按同一具体ID取到9ca真实完整串行秒数，其余10对主要是迁移归位/新增接力命名，不能把不存在的精确秒数填成推测。750对 measured PC累计533.0566秒、模拟器340.6487秒；逐对取较慢一端为**不合规的最大删除假设**是555.2834秒＝9:15.28，逐对较快一端是假设318.4220秒＝5:18.42。它们涵盖大量必须保留的独立后端运行/真实输入/不可逆交易；所以实际可证明等价候选远低于这个虚拟值。此上界限于750个有精确旧时间的配对，并非声称全量所有潜在重复一定少于600秒；未配对部分与多次内部识别仍需独立证据。不能从相同fixture或相同测试名直接推断两端生产行为一样。

阶段2真正的同机完整串行44:08.27→36:09.26（少7:59.01、18.09%）；阶段3、4另有定向严格证明和最终完整功能验收，但无最终同机串行性能A/B。b732 四组总墙钟分组680.45/761.57/556.83/721.09秒（最慢12:41.57），不能与用户本地单进程50–60分钟混比，也不能宣传比之前四机实际709.15秒更快。至今没有证明从60分钟恢复至20多分钟。

## 五、建议：架构治理与本机墙钟分开

**P0有证据但不是十分钟：** 以当前逐ID审计为治理底稿，为新增ID登记唯一风险或已有见证对应关系；优先上述真实链路共同前置和相同真实算法结果的重复断言；只定向验证涉及的真实入口/风险。新测试不再机械按场景×后端×素材做全笛卡尔积。独立安全分支失败仍须保留，不把本轮优化转变为一串零点几秒的小修小补。实际收益不足600秒就如实说不足。

**独立的单机2-worker资格验证，是保持全覆盖、改善墙钟的合理候选：** 之前 [52266508671](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52266508671) 于单进程资格阶段被Qt日志气泡测试的定时器相位假设偶发失败中断，没有开始双进程完整阶段；不能公布不存在的双进程成绩。实际定时器相位已独立复现、8次稳定真动画观测和整文件验收通过 [52275088153](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/52275088153)，最终b732正式全量也已绿色；修复仅改变测试观测，不改真实生产时序。

如维护者后来授权进行一次真正同机资格试验，固定最终b732、同Windows设备及依赖，使用当前研究入口按文件权重隔离2独立worker（GUI集中到一组，禁止多进程争抢同一窗口，内存/commit压力与失败保护原样），A固定单worker正常全量、B固定2worker正常全量，均严格核对7982唯一节点、全部结果身份/失败/跳过原因及实际子测试，记录墙钟、CPU总成本、RSS/commit、page fault与机器规格。双进程降低的是本机墙钟，不是伪装成单进程算法更快；如果机况不足或失败则不改默认。**本轮不启动任何新全量，等待用户决定。**

结论：旧迁移测试组织已经按证据完成退役，剩余性能目标应继续单独跟踪；当前不应为了把计数或时间“做漂亮”而删掉真实业务风险，也不能把历史移位造成的新ID说成新增功能。
