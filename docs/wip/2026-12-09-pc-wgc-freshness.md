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

## Windows 实机之前和之后

- [ ] 用现有只读探针确认时间戳单位、单调性、与 Windows 输入完成时刻的可比性，以及未来时间偏差。若不能证明同一时钟，不开启输入后门槛。源码里的云端 tick 数不是生产阈值。
- [ ] 在同一 Windows、同一游戏客户区用 GDI/WGC 做不花资源的换页。测源帧龄、换页到首个正确画面的 P50/P95、旧时序帧的拒绝、遮挡恢复、DPI、误拒、句柄/内存、打包启动和原生关闭耗时。现有接口的原生 start/close 调用是同步的，不由等待预算强制中止。
- [ ] 独立验证后台滚轮、真实拖动和 ESC；记录前台窗口和光标的过程变化，不能只比较起终点。滚轮看正确方向的可见位移，拖动用地图原始动作，返回要确认目标页面。已有等价「返回」按钮时可以另验后台点击；不批量替换 ESC。
- [ ] 保留 GDI 和现行前置策略，不默认切换，不消费资源，不绕过用户停止，也不把可后台捕获说成可最小化。

定向命令：从以 auto_game_unified 为导入包名的仓库环境执行 python -m pytest -q tests/test_pc_capture_wgc.py tests/test_pc_wgc_freshness_probe.py tests/test_background_input_evidence.py。Windows 游戏实机仍待验。
