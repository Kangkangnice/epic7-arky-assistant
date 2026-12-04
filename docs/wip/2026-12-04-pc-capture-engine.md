---
route: PC 截图引擎专项
status: in-progress
owner: ChatGPT / 本地 Agent
started: 2026-12-04
next_step: 启动游戏客户端进入大厅，先采原版与新 GDI 的同条件基线，再决定资源复用是否必要
---

# 交接单：PC 截图速度与稳健性专项

## 一、现在做到哪一步

基线 main 为 `6e985046536ea61cf6139665ce9d913da6ccdc75`。本分支为未验收的开发候选，未合并、未发布。只处理 PC 抓帧，不改变模拟器、路线、识别阈值或资源规则。现有十次指数退避暂保留，等真实失败分布后再调整。Windows 真机及仓库完整检查在远程 Linux 环境不可执行，不能将 API 提交视为门禁通过。

2026-12-04 晚在本地 Windows 复核（Python 3.13.14，项目正式虚拟环境），代码检出在独立工作树 `pc_capture_engine_20261204`，主工作区的未提交改动未被触碰：

| 检查 | 结果 |
|---|---|
| ruff、mypy（30 个受检文件）、compileall | 全部通过 |
| 截图专项回归（GDI、WGC、窗口、后台输入、Runtime） | 86 项通过 |
| 全量离线回归 | 4035 通过、59 跳过、1331 子用例通过，退出码 0，用时 23 分 56 秒 |
| 黑帧判据等价性 | 557 张真实夹具图加 7 张合成图，`is_invalid_rgb` 与原 `frame.std() < 1.0` 判定完全一致 |

等价性对照覆盖纯色红一类边界：通道内方差为 0、全局方差非 0 的图仍判为有效帧，与原实现一致，未放宽口径。上述结果为本地 Python 3.13 环境证据；CI 基线为 3.11，两者不能互相替代。真机性能、像素一致性与长跑稳定性仍未执行。

### 真机只读基线（2026-12-04 21:00–21:50）

Windows 11 家庭版，AMD Radeon 集成显卡，游戏客户区 1920×1080、普通窗口、非最小化。两版同一 Python 3.13.14 环境、同一采样间隔 0.05 秒、同一大厅页面，全程不点击、不发送输入。

| 组 | 请求数 | 成功 | P50 | P95 | P99 |
|---|---:|---:|---:|---:|---:|
| 原版 `6e98504`（正式） | 10000 | 10000 | 54.09 ms | 66.82 ms | 75.17 ms |
| 原版 `6e98504`（试测） | 1000 | 1000 | 62.12 ms | 79.34 ms | 105.71 ms |
| 候选 `c5278ed`（试测） | 1000 | 1000 | 22.47 ms | 29.99 ms | 43.98 ms |
| 候选（正式） | 10000 | 3358 | 18.28 ms | 25.61 ms | 30.57 ms |

同条件连续对比取两组一千次试测：P50 降低 63.8%，P95 降低 62.2%，P99 降低 58.4%，超过 30% 目标线。

候选正式组在第 3358 次之后游戏窗口被最小化，后续 6642 次按「窗口非最小化」拒绝，属测量环境失效，不计入性能比较；该组未凑满一万次，需在窗口保持非最小化的条件下重跑。两组正式采样均零失败、零重试，因此黑帧与异常等待仍无真机样本。

## 二、已经改了什么

| 文件 | 改了什么 / 为什么 |
|---|---|
| `core/pc_capture_gdi.py` | 新增同步 DIBSection 后端，显式 Win32 签名，BitBlt 后 GdiFlush，直接读像素并复制成独立 RGB，分类 API 错误与清理异常。解决原 GetDIBits 调用时位图仍选入 DC 的问题。 |
| `core/pc_window.py` | 接入 GDI 后端，保持原始标准差判据、画布、输入及退避契约；日志增加失败阶段和恢复耗时，重试等待可响应既有停止机制。 |
| `core/runtime.py`、`main.py` | 增加 Runtime 公共停止检查入口，且只给实跑 PC 截图等待接线；模拟器原有调用链不变。 |
| `tests/test_pc_window.py` | 新增停止信号在等待及 native 抓帧结束时阻止继续交付画面的回归。 |
| `tests/test_pc_capture_gdi.py` | 模拟 API，检查颜色、内存所有权、调用顺序、失败与清理。新增测试尚未在目标 Windows 执行。 |
| `core/pc_capture_wgc.py`、`tests/test_pc_capture_wgc.py` | 独立 WGC 实验会话及模拟回调回归；指定 HWND、单读者、有界事件等待、只复制请求帧、拒绝旧时间戳、关闭时失效。未接入业务或默认依赖。 |
| `tools/probe_pc_wgc.py` | 只读 WGC 探针，记录原始窗口帧尺寸、序列、原生时间戳、到达时间及超时；不猜测裁剪、不点击、不自动恢复最小化窗口。 |
| `tools/benchmark_pc_capture.py` | 只读性能探针；记录逐次耗时、窗口查找/几何/抓帧与质量/画布/退避阶段总耗时、重试事件、成功率、P50/P95/P99、进程 CPU 与 RSS；不发送输入、拒绝还原最小化窗口。 |
| `core/pc_capture_gdi.py`（2026-12-04 本地） | 清理失败时保留原始失败阶段，不再用 cleanup 错误覆盖主因；新增 `cleanup_failed` 标志供调用方判定硬停。原实现只把 BitBlt 失败留在 `__context__`，日志上只剩 DeleteDC，故障定性会跑偏。 |
| `tools/benchmark_pc_capture.py`（2026-12-04 本地） | 补 GDI / USER 对象数采集（起始、峰值、结束），验收要求证明长跑不持续增长；重试次数改为结构化计数，不再依赖日志文案匹配，改文案不会让指标静默归零。新增 `tests/test_benchmark_pc_capture.py`。 |

设计依据：Microsoft CreateDIBSection / GetDIBits / GdiFlush 官方规范。全 RGB std 判定改为 OpenCV 通道统计合成全图方差，临界值仍调用原 NumPy std。远程 Linux、NumPy 2.3.5/OpenCV 4.13.0 的 23 组合成 1080p 对照判定一致；随机图 60 次局部计算 P50/P95 原 12.86/18.131 ms，新 1.911/2.248 ms。仅为算法局部证据，非目标依赖版本、Windows 或整链路性能。此次仍按次释放 native 资源，API 签名对象复用；尚未接入跨请求的持久 DC / 位图生命周期，避免缺少显式 close 时泄漏。

## 三、没做完的是什么

- [x] Windows 静态检查、全量离线回归与 CI；修复任何失败。对照核心安全测试，重点保证抓帧失败停止、全屏拒绝、画布不变。（2026-12-04 本地通过，数据见第一节；CI 为 Python 3.11，本机为 3.13，仍是两套证据）
- [x] 先用原版 worktree 建基线。原版一万次完整；候选一千次试测、正式组 3358 次有效。原始 JSON 与探针脚本留在本地 `runtime_logs/`，未入库。GDI/USER 对象数已纳入探针。
- [ ] 验证 DIBSection 的像素一致性：本次只确认两版通道顺序一致（两帧均为红大于绿大于蓝，未出现红蓝互换）。大厅画面持续动画，同一版本连抓两帧即约有 150 万像素差异，逐字节比对必须在静止页面进行，尚未完成。遮挡、多屏/DPI、网络重连、尺寸变化同样未测。
- [ ] 设计并实施跨请求 GDI 资源复用：明确线程所有权、close、每日 probe 与单路线 Runtime 的资源生命周期；窗口/设备变化重新建资源。窗口安全身份缓存也待设计，保留现有唯一性校验。
- [ ] 完成 WGC：已新增独立实验会话/只读探针，候选 windows-capture 2.0.1（MIT、PyPI cp39-abi3-win_amd64 wheel，可支持 CPython 3.11；尚未安装或核验实际 wheel API），参考 https://pypi.org/project/windows-capture/2.0.1/ 和 https://github.com/NiiightmareXD/windows-capture/tree/main/windows-capture-python 。在隔离环境运行探针，核对原生时间戳是否确为 SystemRelativeTime 的 QPC 100ns 单位、Native stop 是否及时关闭、实际 CPU/GPU 开销、静态页无新帧、Windows 版本、目标客户区精确裁剪、色彩/DPI/多显示器与冻结版。上游已有尺寸变动和边框相关 issue，不得直接信任原始窗口帧为客户区。必要时改独立 WinRT/D3D11 小型适配。无真实验证不得作为默认通道。
- [ ] 双后端管理：能力和正确性先验、同条件性能测试、会话重建、有界切换与冷却；只允许验证通过的后台后端，不允许桌面/前台降级。
- [ ] 建立跨输入时效屏障（click/swipe/back/wheel/wake 等所有输入通道）；以帧采集时间而非读取时间判断，静态页面、缓冲旧帧、窗口重启及会话更换要有反例。不得用 last_frame 作为业务截图。
- [ ] 分类故障恢复：统一 deadline 预算，黑帧与 API 故障分开，正常转场不频繁切后端；已有 Runtime ManualStop 轮询接线和测试候选，待 Windows CI 验证；原生 API 阻塞本身不可由该等待机制中断。当前未缩短旧等待，避免未测情况下破坏重连能力。
- [ ] 诊断及选型指标纳入现有 Runtime 日志/运行统计；评估必要的错误码（只在 API 文档支持时），防止高频日志扰动性能。
- [ ] 完成正式包、10000 次稳定抓帧/100 次转场/8 小时运行、业务路线真机回归（刷书签需明确资源授权）、模拟器全量回归。指标：稳定 P50/P95 降低至少 30%，异常等待总耗时降低至少 50%，首次有效抓帧 >=99.9% 为目标；旧帧/错误窗口/截图抢前台/错误坐标/误购买为零观测；不接受未经测量的性能承诺。
- [ ] 写回长期文档及索引，按规范复审 Doc-reviewed，合并时删除本交接单；不得擅自合并发布。

本轮补充的两条待确认：

- 资源复用（原第四项）在拿到原版与新实现的同条件基线前不启动。没有数据无法判断收益量级，也无法解释「复用后仍不达标」该往哪查。
- 窗口侧 `GetClientRect` 的签名绑定时机待复核：`GdiCapture` 构造时才设置 argtypes，而 `_rect()` 在首次抓帧之前已经调用过，64 位下未签名调用按 `c_int` 传 HWND。实际句柄值均小于 2^31，风险低；是否提前到窗口构造时绑定，由维护者决定，本轮未改。

## 四、下一个人第一步该干什么

在仓库父目录执行（Windows Python 3.11；若有本地改动，使用独立 worktree）：

    git -C auto_game_unified fetch origin
    git -C auto_game_unified switch feature/pc-capture-engine
    python -m ruff check auto_game_unified
    python -m mypy --config-file auto_game_unified/pyproject.toml
    python -m pytest -q auto_game_unified/tests/test_pc_capture_gdi.py auto_game_unified/tests/test_pc_window.py auto_game_unified/tests/test_pc_window_background.py
    python -m auto_game_unified.tools.benchmark_pc_capture --samples 1000 --scenario stable --out auto_game_unified/runtime_logs/capture_gdi.json

WGC 实验仅在隔离 Windows 测试环境安装候选依赖（先核查来源与许可）：

    python -m pip install windows-capture==2.0.1
    python -m auto_game_unified.tools.probe_pc_wgc --samples 100 --out auto_game_unified/runtime_logs/capture_wgc_probe.json

此探针严格等待新事件，静态页可能超时；不能直接与 GDI 全请求成功率对比。原始帧不进入 Runtime。WGC 真实时间戳域、裁剪、会话关闭和打包仍待核实。

运行探针前使游戏处于非最小化窗口模式、1920x1080 客户区。先测稳定页面，再由人工进行非资源消耗转场并标注场景。基线与新方案分别采样，禁止比较不同机器或混合统计。探针不点击、不改变游戏设置。必须确认目标系统和游戏环境后才能进行真实业务动作。

## 五、坑（试过但没用的）

远程容器无法解析 GitHub 域名，不能直接 clone 或运行完整 Windows 仓库测试；通过 GitHub 接口创建候选分支。WGC 已有独立实验会话/探针，但未引入正式依赖、未完成真实采集验证和生产接线，不能声称已完成 WGC 上线；不能以改变等待或隐藏日志替代实测。DIBSection 必须先同步再读取，返回帧必须独立拥有内存。
