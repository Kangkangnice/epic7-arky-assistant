---
route: 公共架构解耦与复杂度治理
status: in-progress
owner: architecture-agent
started: 2026-12-08
next_step: 读取固定基准提交的只读架构审计报告，核对候选依赖环和行为回归证据
---

# 交接单：公共架构解耦与复杂度治理

## 一、范围与基准

基准为 `bfb9a25ba64a3034ffecd146f01704f2555735e7`，21 条注册路线。前一专项完整离线回归 4299 passed、79 skipped、1357 subtests passed（PR #67，run 47976340268）。不将其视为所有路线的实机通过记录。

当前仅做阶段 00。生产行为、资源规则、默认设置、判据、坐标、重试预算、支持范围均不改。后续分阶段评审，涉及共享契约变更先由维护者确认。

## 二、阶段与交付

| 阶段 | 交付与验收 |
| --- | --- |
| 00 基线 | 固定提交的静态规模、导入关系、潜在环、函数热点、重复体候选；逐条核对调用关系与现有业务回放。静态候选不得直接认定死代码。 |
| 01 平台边界 | 核对现有 Runtime 与设备能力，不另造重复抽象；隔离平台专属 I/O，保持输入、坐标、异常语义及双端回放。 |
| 02 执行框架 | 比较 ModeRunnerBase、TransactionalRunnerBase 和独立循环；仅抽取语义等价能力，保持交易回执和状态提交边界。 |
| 03 导航与弹窗 | 按观察、决策、执行、所有权划分职责；保持优先级、授权、输入和回执。 |
| 04 路线注册 | 减少独立重复声明，核查静态检查与生产安全门槛，不绕过门禁。 |
| 05 模块与资源 | 按内聚职责处理大型模块；测试图片先审引用和可恢复性，不按大小删减。 |

每阶段比较动作序列、状态、次数、回执和退出结果；全量回归、视觉基线和打包按项目既有政策运行。实机需单独验收。不以行数减幅作为成功指标。

## 三、当前证据与下一步

本阶段新增 `tools/architecture_audit.py`：标准库、只读指定 Git 提交，不导入被测源码。报告包含全部 Python 物理行、注释及 docstring 触及行、生产静态导入边、潜在依赖环、平台依赖候选、函数跨度及决策点、相同 AST 函数体候选。条件及延迟导入同样计入静态图，不等同于启动时循环；动态导入、平台调用、近似重复、真实死代码需人工或运行证据复核。

现有反向依赖测试、路线合规工具、视觉基线及回归政策继续使用，不复制业务契约。

- [x] 获取固定基准报告，核对四组静态环的导入位置；重复体仍为候选，尚未证明共享语义。
- [ ] 核对 Windows/ADB/Qt 调用的真实边界、现有适配接口与动态导入。
- [ ] 按关键路线建立动作及结果对照清单，明确未覆盖范围。
- [ ] 对候选死代码与素材逐项核对引用、独立用途及复现价值。
- [ ] 提交阶段 01 的具体改动范围及验收方案；尚未开展生产重构。

### 固定基准实测

来源：GitHub Actions run [47982899890](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/47982899890)，job 147196241005，基准 SHA 与第一节一致，零 Python 解析错误。

| 范围 | Python 文件 | 物理行 | docstring 触及行 |
| --- | ---: | ---: | ---: |
| 生产及打包 | 143 | 66973 | 6603 |
| 测试 | 201 | 79922 | 6982 |
| 工具 | 55 | 11562 | 864 |
| 总计 | 399 | 158457 | 14449 |

全仓 2127 个 Git 文件、1050676380 字节。生产静态导入边 613，平台导入候选记录 212（含同一导入语句的子模块名扩展，非 212 个独立调用）。候选环 4 组：

| 模块 | 核对结果 |
| --- | --- |
| core/failure_history.py 与 core/runtime.py | failure_history:14-16 的 TYPE_CHECKING 导入，不是启动循环 |
| desktop_qt 包与组件 | __init__.py:11 延迟导入 app；包级静态边保守纳入，不能视作真实启动环 |
| navigation.py 与 vision_calibration.py | navigation:1099 延迟导入 LobbyCalibration；calibration:17 导回导航，检查校准职责及调用时机 |
| route_metadata.py 与 main.py | route_metadata:97-98 在函数内读取 modes/navigation/main；main:49 导入校验器；反向读取 desktop/catalog 是明确结构耦合候选，迁移检查须保留运行安全语义 |

函数热点（决策点为 AST 启发式，非正式圈复杂度）：

| 文件及函数 | 函数行跨度 | 决策点 |
| --- | ---: | ---: |
| hero_synthesis.py:717 next_action | 656 | 118 |
| runner_base.py:675 run | 572 | 113 |
| core/battle_supervisor.py:146 run | 438 | 99 |
| navigation.py:1111 _observe_page | 343 | 67 |
| navigation.py:1715 _transition | 342 | 64 |
| global_popups.py:1813 _find_popup | 375 | 61 |
| side_story.py:1035 _side_decision | 341 | 44 |
| home_return.py:173 return_home_v2 | 297 | 38 |

8 组相同 AST 函数体候选：宠物/圣域 observe_page；活动剧情/支线 observe_battle；骑士团/迷宫/宠物/圣域 _log_cycle_completed；英雄视觉/重复/主线 _scaled_point；打包/发行校验 sha256；骑士团/迷宫 observe_page；社区数字/骑士团数字 glyph_score；骑士团/补星/世界首领证据构建器。不能据此直接合并：需查各函数签名、全局名称、状态副作用和业务语义。

平台边界初查：core/runtime.py:89 已支持回调注入，不应另造平行 Runtime。main.py:225-280 是 PC/模拟器装配点，保留 PC 输入模式/校准及模拟器输入自检。community.py:2614-2647 在路线内检查 Epic7Window 类型、从 Runtime._capture 的 __self__ 推断窗口并自行构造 PortraitChannel；core/portrait.py:17 直接导入 Epic7Window。这是阶段 01 优先核实的具体接缝，不放宽社区仅模拟器的当前支持范围。尚未完成所有动态平台调用及真实设备验证。

## 四、下一步命令

在仓库根执行：

```powershell
python tools/architecture_audit.py --ref bfb9a25ba64a3034ffecd146f01704f2555735e7
```

报告不持久化到生产目录；需要存档时使用 Git 忽略的运行日志目录或 PR 证据。阶段合并前将有效结论写回现行文档，移除本交接单。

## 五、限制

当前环境通过 GitHub API 提交，不能宣称本地钩子或实机已执行。一次性基准工作流已取得原始报告；本批移除，不加入长期 CI。审计工具定向测试和 PR 门禁结果另行核实。
