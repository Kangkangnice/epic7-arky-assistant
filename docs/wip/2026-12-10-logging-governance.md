---
route: 日志治理
status: in-progress
owner: cloud-agent
started: 2026-12-10
next_step: 核对候选 CI、独立审阅与本地验收；仍有无证据的广泛分级及去重不做
---

# 日志治理专项交接

## 当前状态

固定审计基线 1502c5bb1ead1d96144c121444e79fc4076197eb，创建独立分支。盘点150个生产 Python 文件，不代表逐条审计完成。已提交五批生产代码及本批规范和遗漏修复；未运行测试。

## 同行调研

- MAA：[任务回调协议](https://docs.maa.plus/zh-cn/protocol/callback-schema.html)，任务链、子任务、识别目标、重试上下文。
- ALAS：[源码](https://github.com/LmeSzinc/AzurLaneAutoScript/tree/1be8b436e4039c5df2de6aef66df2f9142bf0f66)，module/logger.py、module/device/control.py、module/device/screenshot.py：毫秒时间戳、异常堆栈、操作参数、拒绝原因、实际尺寸和抓帧结果。
- 三月七助手：[源码](https://github.com/moesnow/March7thAssistant/tree/10680a2736bc3949275f719b022a173df561a631)，utils/logger/logger.py、utils/crash_log.py、module/screen/screen.py：日志分级、崩溃记录、匹配得分、点按回执和页面验收。
- BetterGI：[源码](https://github.com/babalae/better-genshin-impact/tree/1ec7f389a8f0a2612e6eb95a63dbc33cd8c25f20)，GameTask/AutoDomain/AutoDomainTask.cs、GameTask/TaskProgress/TaskProgress.cs、GameTask/LogParse/ExecutionRecord.cs、GameTask/LogParse/LogParse.cs（BetterGenshinImpact/ 下）：业务步骤、识别文字、独立执行记录、文本解析兼容性。

同行也有推测性文案和文本耦合，不照搬。真实故障案例已完成首轮调研，见下节。

## 已核实问题与候选

| 编号 | 基线位置 | 证据及方向 |
|---|---|---|
| L01 | core/runtime.py:245-302 | 操作日志先于底层调用；区分发起与结果 |
| L02 | core/runtime.py:315-323 | 通用停止信号被写成按 P |
| L03 | games/epic7/unknown_screen.py:181-193 | 未检测到明显变化被写成画面静止 |
| L04 | core/runtime.py:325-335 | 保留秒级时间戳（维护者明确要求，避免日志冗长） |
| L05 | core/runtime.py:328-335 | 日志 I/O 异常传播风险候选，需核对上层 |
| L06 | games/epic7/navigation.py:1799-1847 | 锚点未命中被推测为入口不存在或改版迁移 |
| L07 | games/epic7/arena.py:2599,2643,2830 | 收尾文案含猜测，快速战斗落点被推测为点击未生效或取消 |
| L08 | games/epic7/community.py:684-685,1152-1154,1895-1911 | 颜色识别未命中推测按钮状态，网络提示推测断网或维护，入口未命中推测搬迁 |
| L09 | games/epic7/story_star.py:777-783 | 尝试达到上限推测配置不满足通关条件 |
| L10 | games/epic7/knights_donation.py:1086-1097 | 未见出口证据与未生效表述不一致 |
| L11 | games/epic7/world_boss.py:1310-1330 | 未见战斗画面或动作回执被扩大为未开启/未生效；需核对业务契约 |
| L12 | core/runtime.py:219-234; games/epic7/global_popups.py:2291-2306; games/epic7/daily_tasks.py:155-178 | 弹窗处理计数被写成断网并覆盖结果卡首要原因；现有测试固化错误归因 |
| L13 | desktop/report.py:87-91; docs/INCIDENT_TRIAGE.md | 低匹配分数被直接归因为页面不符或模板失效，判错归因为排他性不足 |
| L14 | tools/triage_report.py:221-227,261-266 | 缺失数值被显示为低于阈值，缺失 observed 被显示为 miss |
| L15 | core/pc_window.py:542-565 | 无效帧且距输入较近被命名为等待画面就绪；保留现有重试 |
| L16 | desktop/preflight.py:56-85; desktop/run_progress.py:42-56 | 固定文案及错误码消费契约，改动前核对兼容性 |

## 实施原则与边界

保留现有日志入口、轮转、诊断包、环境结构化事件和脱敏。优先记录业务阶段、实际观测、动作发起、可取得回执、规则及结束条件。推测仅可作为明确标识的独立排查建议，不进原始结论。不得增加取图/OCR，不改变重试、判页、任务流程及资源规则。不新增日志框架作为默认方案。保留已有消费契约或同步迁移并补回归。

## 待完成

- [ ] 核对剩余生产模块、异常出口、决策理由及所有消费者；建立逐调用点覆盖矩阵。
- [x] 同行真实故障案例首轮调研。
- [ ] 核实 L04/L05/L11/L16 影响；完成其他问题精确上下文与验收条件。
- [x] 综合方案、划分提交批次。
- [ ] 各批定向测试及独立审阅。
- [ ] 合并前移除交接单，将长期规则写入现行规范。

## 下一个人第一步

核对 main 与专项分支 SHA，读取 AGENTS.md、docs/STATUS.md、docs/README.md，再继续审计。不得将本交接单当作全量审计完成报告。

## 真实故障案例与实施依据

- [三月七 #1408](https://github.com/moesnow/March7thAssistant/issues/1408#issuecomment-6998368949)：作者要求查看 DEBUG 模板分数；用户反馈目标画面已出现，不能把转场验收失败等同输入失败。
- [BetterGI #4014](https://github.com/babalae/better-genshin-impact/issues/4014#issuecomment-7285311421)：排查回复指出正常的图标缺失日志并非根因，实际两个失败出口未记细节；发行版源码身份仍需确认。
- [MAA #19298](https://github.com/MaaAssistantArknights/MaaAssistantArknights/issues/19298)：任务链、前序任务、待识别目标和重试事件可定位失败环节；不据此断言触发原因。
- [ALAS #1315](https://github.com/LmeSzinc/AzurLaneAutoScript/issues/1315)：用户报告截图8.7GB、日志超过1GB，保留有界记录和轮转。

## 实施批次（维护者授权开始）

1. 公共语义 L01/L02/L03/L15：操作发起、停止信号、视觉变化、抓帧；不改调用顺序及重试。
2. 故障归因 L12：网络提示与实际断网分开，原始失败原因不被历史弹窗覆盖；同步汇总、通知和测试。
3. 路线语义 L06–L11 及 repeat：按实际判据修正文案，不改状态机。
4. 诊断及消费者 L13/L14/L16：缺失证据不可当未命中；区分排查建议和事实，保持解析兼容。
5. 基础能力 L04/L05 及关键 OCR 失败出口：先证实收益和影响；无必要不改，禁止新增抓帧、OCR 或匹配。
6. 剩余覆盖复核、现行规范、回归、独立审阅与本地交接。未经授权不合并。

验收：每条关键结论有对应代码判据；不改变任务、输入、资源、超时、重试及退出条件；保持前端和通知契约；不增加识别负担或无界日志；真实报告测试状态。API 提交不能代替本地检查。

## 已提交实施记录

- 01 de74d50：公共操作、停止、画面和抓帧文案。
- 02 08495b6：网络提示计数与失败汇总。
- 03 e1cc40b：业务路线及相关断言。
- 04 1e1d55c：诊断分数缺失状态及排查说明。
- 05 11a5962：日志文件 OSError 隔离及回归用例；时间戳按维护者要求恢复原秒级格式。
- 06 本提交：现行规范、诊断根因未确认口径、事务执行器候选动作与模拟器身份提示。

剩余：全量调用点和解析契约覆盖仍未证实；OCR失败出口按实际收益评估，不变更引擎接口；执行定向及共享回归、文档复审和独立差异审核。未通过验收不合并。API 提交未执行本地门禁。

## 第二阶段：日志架构治理

固定同行源码：ALAS 1be8b436（module/logger.py、alas.py、gui.py）；三月七 10680a27（utils/logger/logger.py、appendfilehandler.py、crash_log.py、module/logger/__init__.py、main.py）；BetterGI 1ec7f389（App.xaml.cs、ConditionalLogEventSink.cs、TaskProgressManager.cs、ExecutionRecordStorage.cs）；MAA [43027d5e](https://github.com/MaaAssistantArknights/MaaAssistantArknights/tree/43027d5e83b7621f1631eabb9d24d564f30aa7d2)（Logger.hpp、AsstMsg.h、Assistant.cpp、回调协议）。共同原则是集中日志基础能力、保留独立业务事件和必要诊断产物。不复制全局单例、Rich、Serilog 或 C++ 实现。

A1/A2：公共 logging_service，Runtime、Worker、preflight 迁移，保留现有秒级时间戳、文件名、大小及备份数量、UTF-8 和环境日志 LF。环境检测结构化快照和任务进度协议不变。新增公共存储回归；API 提交待 CI。A3 事件解耦须先确认所有生产与消费端；A4 分级和异常留证按真实缺口；A5 冗余和 A6 架构护栏按实际收益。禁止无关业务修改。

A3：显式 started 事件及共享协议，桌面实时进度禁用普通模式行解析。A4：首故障保留最多32个实际调用位置，不记录局部变量；明确基础设施异常分级，正常日志格式不变。A5：统一轮转文件枚举；异常退出尾部输出有独立留证价值，不删除。A6：规范接入，待静态护栏与完整回归。上述为提交内容，验收以实际 CI 为准。

本批补齐公共轮转枚举至首故障包，添加针对现有接入点的静态回归；核实并修正抓帧尝试次数、未知画面等待计数、未配置诊断目录的事实表述。仅文案和存储调用调整，不改变判据或控制流。当前未执行完整回归，PR 不自动合并。
