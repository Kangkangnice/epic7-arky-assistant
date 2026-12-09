---
route: PC 后台抓帧与输入实验
status: in-progress
owner: 小刘
started: 2026-12-09
next_step: 先复用只读取图探针校准 Windows 原生时间，再在同一游戏窗口测 GDI/WGC，后台输入分别测。
---

# PC 后台抓帧与输入实验交接

## 当前状态

实验只验证独立的时效/恢复策略和输入结果判定，不接入生产窗口、识别或输入。GDI 仍是正式 PC 默认，模拟器 ADB 不变。现有窗口截图和游戏动作不受本分支影响。

## 文件与职责

| 文件 | 职责 |
| --- | --- |
| core/pc_wgc_freshness_probe.py | 复用已有 WGC 会话接口；由调用方提供已校准的源时钟和输入后门槛。拒绝旧帧、重复、过期和超前帧；预期有变化且无合格帧时才允许限次重建，两个会话共用等待预算；不返回缓存。 |
| tools/background_input_evidence.py | 不发送输入。根据目标窗口、原前台、持续监控结果和两个确认为输入后的可读帧，分别判滚轮、拖动和 ESC。消息已投递、画面不明确、焦点改变或只出现一帧都不能判通过。 |
| tests/test_pc_wgc_freshness_probe.py、tests/test_background_input_evidence.py | 用假会话、假时钟和可重复样本做正反例。 |

## 本地执行入口

在仓库父目录用 Python 3.13.14。WGC 依赖只装进实验虚拟环境（`windows-capture==2.0.1`），先验证能原生加载和关闭，默认发行依赖不变。

```powershell
python -m auto_game_unified.tools.pc_capture_compare --samples 120 --out results/pc-covered.json
python -m auto_game_unified.tools.pc_capture_compare --samples 120 --visible-reference --out results/pc-visible.json
python -m auto_game_unified.tools.pc_background_messages escape --out results/escape-plan.json
```

- 第一条只抓同一游戏窗口，不要求前台。可见对照要求游戏在前台、客户区完整可见；在无消费页面往返并停留以便对照。报告交替 GDI/WGC 采样顺序，记录全部/可用请求的 P50/P95，以及两侧可见图相同时的像素对照。匹配上一次可见稳定图才标作 `matches_prior_reference`；普通像素差异不认作旧帧。无截图文件，只写摘要和哈希。
- 输入工具默认只打印计划到 JSON，不发消息；滚轮和拖拽用游戏客户区坐标 `--point X Y`（拖拽还需要 `--end X Y`）。本地 Agent 在人工确认无资源消耗的页面、游戏确实非前台且目标地址安全后，才按每项一次加 `--send-on-safe-page`。工具不置前、不移动光标、不重试，只在目标仍是同一窗口时为中断的合成动作尝试一次释放。
- `sent` 是系统接收了消息序列，不代表游戏做到了。输入日志中的焦点与鼠标只在消息间采样，不能当成持续监控证明。需另录观察期，并用完成时间之后的新源帧核对行向预期方向移动或返回到预期页面，再交离线判定。没有可比源时钟或证据不全就记未知；禁止自动标成支持。每种动作分别验，可点击等价返回键另验。

## 云端验收

33 项定向回归通过（含原 WGC 探针、源帧时效与恢复、输入证据、同窗比较和消息探针）。Ruff、核心实验模块类型检查与编译通过。已下载确认 Windows x64 / Python 3.13 可选到 `windows_capture-2.0.1-cp39-abi3-win_amd64.whl`；这只是发行文件可选到，不等于在 Windows 成功加载、取帧或与 Qt 共存。此次没有启动真实游戏、消耗资源或发送窗口消息。

## Windows 实机之前和之后

- [ ] 用现有只读探针确认时间戳单位、单调性、与 Windows 输入完成时刻的可比性，以及未来时间偏差。若不能证明同一时钟，不开启输入后门槛。源码里的云端 tick 数不是生产阈值。
- [ ] 在同一 Windows、同一游戏客户区用 GDI/WGC 做不花资源的换页。测源帧龄、换页到首个正确画面的 P50/P95、旧时序帧的拒绝、遮挡恢复、DPI、误拒、句柄/内存、打包启动和原生关闭耗时。现有接口的原生 start/close 调用是同步的，不由等待预算强制中止。
- [ ] 独立验证后台滚轮、真实拖动和 ESC；记录前台窗口和光标的过程变化，不能只比较起终点。滚轮看正确方向的可见位移，拖动用地图原始动作，返回要确认目标页面。已有等价「返回」按钮时可以另验后台点击；不批量替换 ESC。
- [ ] 保留 GDI 和现行前置策略，不默认切换，不消费资源，不绕过用户停止，也不把可后台捕获说成可最小化。

定向命令：从以 auto_game_unified 为导入包名的仓库环境执行 python -m pytest -q tests/test_pc_capture_wgc.py tests/test_pc_wgc_freshness_probe.py tests/test_background_input_evidence.py。Windows 游戏实机仍待验。
