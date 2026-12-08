# 公共导航、接力与跨端覆盖义务（迁移候选）

适用代码基线：`e1ee0e8`；只审计本次列出的公共消费者，不是全部206个测试文件的审阅结论。

| 覆盖义务 | 当前真实消费者 | 迁移边界 |
| --- | --- | --- |
| 导航计划的结构、自洽、接力白名单、装配时拒绝非法声明 | tests/test_navigation_plans.py（PlanDeclarationTests、PlanInvariantTests 等） | L0/L2 已有结构化契约；保留，不再为相同声明重做全屏回放 |
| 真实入口定位、可见性、点击坐标及稳定目标页 | tests/test_navigation.py（共享大厅三入口、跨端布局变体、世界首领导航） | L1/L3/L4；实际读图与目标进入不能用计划声明替代 |
| 受控失败、黑屏、弹窗遮挡、转场等待、重试预算 | tests/test_navigation.py（black_frames、static_unknown_screen、ineffective_navigation_click、season_transition 等） | L2/L3；安全守卫及真实反例仍需独立证据 |
| 注册接力探针真实页面和状态更新 | tests/test_resume_contracts.py::test_the_registered_probe_adopts_each_witness_state | L2；与纯页面一致性不同，不因同一张图而删除 |
| 两个实际 matcher 策略的同帧页面一致性 | tests/test_vision_backend_parity.py::test_page_observation_matches_across_backends | L4；显式 matching_backend，不能仅按模板目录标记比较 |
| Runtime 业务闭环含入口、回执、受控返回 | tests/test_shared_pc_business_replay.py / test_shared_pc_remaining_routes.py | L3/L4；需要真实完整代表场景，不能仅用结构化计划或视觉测试替代 |
| 多任务间必须回大厅才开始下一路线，真实回执与倒计时 | tests/test_shared_pc_daily_combo.py::test_real_daily_combo_waits_for_lobby_before_next_route | L3；跨路线独立义务，不因单路线已有返回而删除 |

## 已确认缺陷

tests/conftest.py 在每个用例前后设置 matcher 默认后端为 pc；core/matcher.py 的 active_backend 由 ContextVar 或默认值决定，TemplateDir 不切换该值。原有 parity 测试的两种目录装配不能证明两种实际匹配策略均执行；共享大厅入口坐标及真实转场测试也存在相同问题。本候选显式切换上下文且保留原样本选择与断言；缺少必需整屏证据不再跳过。另有真实双端 run_mode 回放自带生产 scope，不受该缺陷推断影响。新候选若暴露真实后端差异，应保留失败证据并审查正确预期，不能为通过而降低阈值或直接修改生产策略。

## 性能和素材迁移前置条件

- 原 parity 按文件名排序取前12张并要求 native-size，不能用同一目录新增/改名隐式替换样本。保留当前选择直到本机原始清单或真实收集确认精确文件与哈希，再冻结明确的正反例见证；不猜测文件尺寸。
- 接力测试含15张迷宫见证，每个声明不同页面或状态；不能因 parity 也使用相同帧而删减。页面相同不等于 resume_from 状态采用正确。
- 真实导航以 observe/_locate/_transition 为边界，已有计划执行器并不等于所有导航状态机可消费企鹅的 atom seam。只有确定实际观察、候选定位、守卫、等待和动作回执各自独立，才可以把公共流程组合测试迁至结构化输入。
- 日常组合和单路线回放的重复入口/收尾计算应在覆盖映射、逐节点耗时及故障敏感性证据到齐后再决定分层；不得将整套公共覆盖重复计为可节省时间。

当前不删除任何原覆盖、不改生产、不预测实际节省。原测试代码及视觉证据保留；独立审阅与CI待完成。
