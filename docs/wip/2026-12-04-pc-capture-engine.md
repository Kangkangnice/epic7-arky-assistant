---
route: PC 截图引擎专项
status: in-progress
owner: ChatGPT / 本地 Agent
started: 2026-12-04
next_step: 在 Windows 检出主题分支，先跑静态检查与 GDI 回归，再采集原版和新 GDI 的同条件基线
---

# 交接单：PC 截图速度与稳健性专项

## 一、现在做到哪一步

基线 main 为 `6e985046536ea61cf6139665ce9d913da6ccdc75`。本分支为未验收的开发候选，未合并、未发布。只处理 PC 抓帧，不改变模拟器、路线、识别阈值或资源规则。现有十次指数退避暂保留，等真实失败分布后再调整。Windows 真机及仓库完整检查在远程 Linux 环境不可执行，不能将 API 提交视为门禁通过。

## 二、已经改了什么

| 文件 | 改了什么 / 为什么 |
|---|---|
| `core/pc_capture_gdi.py` | 新增同步 DIBSection 后端，显式 Win32 签名，BitBlt 后 GdiFlush，直接读像素并复制成独立 RGB，分类 API 错误与清理异常。解决原 GetDIBits 调用时位图仍选入 DC 的问题。 |
| `core/pc_window.py` | 接入 GDI 后端，保持原始标准差判据、画布、输入及退避契约；日志增加失败阶段和恢复耗时，重试等待可响应既有停止机制。 |
| `core/runtime.py`、`main.py` | 增加 Runtime 公共停止检查入口，且只给实跑 PC 截图等待接线；模拟器原有调用链不变。 |
| `tests/test_pc_window.py` | 新增停止信号在等待及 native 抓帧结束时阻止继续交付画面的回归。 |
| `tests/test_pc_capture_gdi.py` | 模拟 API，检查颜色、内存所有权、调用顺序、失败与清理。新增测试尚未在目标 Windows 执行。 |
| `tools/benchmark_pc_capture.py` | 只读性能探针；记录逐次耗时、窗口查找/几何/抓帧与质量/画布/退避阶段总耗时、重试事件、成功率、P50/P95/P99、进程 CPU 与 RSS；不发送输入、拒绝还原最小化窗口。 |

设计依据：Microsoft CreateDIBSection / GetDIBits / GdiFlush 官方规范。全 RGB std 判定改为 OpenCV 通道统计合成全图方差，临界值仍调用原 NumPy std。远程 Linux、NumPy 2.3.5/OpenCV 4.13.0 的 23 组合成 1080p 对照判定一致；随机图 60 次局部计算 P50/P95 原 12.86/18.131 ms，新 1.911/2.248 ms。仅为算法局部证据，非目标依赖版本、Windows 或整链路性能。此次仍按次释放 native 资源，API 签名对象复用；尚未接入跨请求的持久 DC / 位图生命周期，避免缺少显式 close 时泄漏。

## 三、没做完的是什么

- [ ] Windows 静态检查、全量离线回归与 CI；修复任何失败。对照核心安全测试，重点保证抓帧失败停止、全屏拒绝、画布不变。
- [ ] 先用原版 worktree 建基线。可在原版 checkout 临时复制性能探针（不提交），用相同 Python、游戏窗口、后台条件、采样间隔运行；再测本分支。保留原始 JSON、系统/GPU/驱动信息。GDI 句柄和 GPU 利用率另用 GetGuiResources / 系统监控采集。
- [ ] 验证 DIBSection 在目标客户端、遮挡、多屏/DPI、网络重连、黑屏和尺寸变化中的像素一致性；失败原因单独统计。不要通过降低 std 阈值掩盖失败。
- [ ] 设计并实施跨请求 GDI 资源复用：明确线程所有权、close、每日 probe 与单路线 Runtime 的资源生命周期；窗口/设备变化重新建资源。窗口安全身份缓存也待设计，保留现有唯一性校验。
- [ ] 完成 WGC：先验证维护良好、许可兼容的 Python 3.11 x64 依赖和冻结版，或采用独立 WinRT/D3D11 小型适配。CreateForWindow + FreeThreaded FramePool + SystemRelativeTime，目标客户区严格裁剪，禁用光标叠加或明确核验，避免图像缩放。无真实验证不得作为默认通道。
- [ ] 双后端管理：能力和正确性先验、同条件性能测试、会话重建、有界切换与冷却；只允许验证通过的后台后端，不允许桌面/前台降级。
- [ ] 建立跨输入时效屏障（click/swipe/back/wheel/wake 等所有输入通道）；以帧采集时间而非读取时间判断，静态页面、缓冲旧帧、窗口重启及会话更换要有反例。不得用 last_frame 作为业务截图。
- [ ] 分类故障恢复：统一 deadline 预算，黑帧与 API 故障分开，正常转场不频繁切后端；已有 Runtime ManualStop 轮询接线和测试候选，待 Windows CI 验证；原生 API 阻塞本身不可由该等待机制中断。当前未缩短旧等待，避免未测情况下破坏重连能力。
- [ ] 诊断及选型指标纳入现有 Runtime 日志/运行统计；评估必要的错误码（只在 API 文档支持时），防止高频日志扰动性能。
- [ ] 完成正式包、10000 次稳定抓帧/100 次转场/8 小时运行、业务路线真机回归（刷书签需明确资源授权）、模拟器全量回归。指标：稳定 P50/P95 降低至少 30%，异常等待总耗时降低至少 50%，首次有效抓帧 >=99.9% 为目标；旧帧/错误窗口/截图抢前台/错误坐标/误购买为零观测；不接受未经测量的性能承诺。
- [ ] 写回长期文档及索引，按规范复审 Doc-reviewed，合并时删除本交接单；不得擅自合并发布。

## 四、下一个人第一步该干什么

在仓库父目录执行（Windows Python 3.11；若有本地改动，使用独立 worktree）：

    git -C auto_game_unified fetch origin
    git -C auto_game_unified switch feature/pc-capture-engine
    python -m ruff check auto_game_unified
    python -m mypy --config-file auto_game_unified/pyproject.toml
    python -m pytest -q auto_game_unified/tests/test_pc_capture_gdi.py auto_game_unified/tests/test_pc_window.py auto_game_unified/tests/test_pc_window_background.py
    python -m auto_game_unified.tools.benchmark_pc_capture --samples 1000 --scenario stable --out auto_game_unified/runtime_logs/capture_gdi.json

运行探针前使游戏处于非最小化窗口模式、1920x1080 客户区。先测稳定页面，再由人工进行非资源消耗转场并标注场景。基线与新方案分别采样，禁止比较不同机器或混合统计。探针不点击、不改变游戏设置。必须确认目标系统和游戏环境后才能进行真实业务动作。

## 五、坑（试过但没用的）

远程容器无法解析 GitHub 域名，不能直接 clone 或运行完整 Windows 仓库测试；通过 GitHub 接口创建候选分支。WGC 未引入未验证依赖，不能声称已实现；不能以改变等待或隐藏日志替代实测。DIBSection 必须先同步再读取，返回帧必须独立拥有内存。
