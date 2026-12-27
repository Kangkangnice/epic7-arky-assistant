---
status: proposed
date: 2026-12-20
deciders: 项目维护者
supersedes: 0024
superseded_by:
---

# 0025. PC 窗口化自动适配与退出恢复

## 决策

游戏设为窗口模式后，由桌面助手检测并优先校准成原生 1920 × 1080 客户区。游戏所在的物理显示器不足此规格时停止，不拉伸画面、不跨屏。STOVE 独立端和 Steam 使用同一套规则：后台模式下已确认的 GLFW30 游戏普通窗口，仅在实测边框与原生客户区之和至少一轴超过显示器物理尺寸、相应客户区仍不足时才允许去边框；普通调整后的稳定外框可被工作区或游戏限制至不超过请求的较小尺寸。权限、调窗、身份检查失败不进入无边框回退；转换后的首帧检查失败则恢复原窗口。此规则取代 [0024](https://github.com/Kangkangnice/epic7-arky-assistant/blob/1cdaa0c95dd8180f469c619e074162be87961bd4/docs/decisions/0024-stove-1080p-native-fullscreen-background.md) 的 STOVE 游戏原生全屏例外，不修改素材或路线。

窗口校准、检测、抓帧裁剪及输入定位均使用物理像素；Win32 几何查询在物理 DPI 线程上下文中执行，嵌套调用复用同一线程的最外层上下文，退出后恢复原上下文，不使用系统缩放后的逻辑坐标。

助手修改窗口前记录原始样式和位置；标记随具体 HWND 存续，另核对进程启动时间、客户端及物理显示器。无边框转换须稳定达到原图尺寸，并通过首张有效截图检测。任务进程只读桌面会话已确认的记录；不能接管外来无边框或恢复窗口。游戏重启或用户恢复有边框窗口后，只有手动环境检测可重新建立授权；旧窗口已经失效时只清理记录，不向新窗口应用旧样式或位置。启动复检和任务只认已检测的窗口，目标变化即停止。检测完成、停止任务和收起界面均不恢复；助手真正退出才恢复。有记录且原窗口仍可确认时，异常结束后的下次启动可以尝试恢复；不能保证强制结束时立即恢复。

实现依据：[SetWindowLongW](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowlongw)、[SetWindowPlacement](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowplacement)、[SetPropW](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setpropw)。不提升权限、不绕过系统限制。

## 发布门槛

- 用正式包分别从有边框的 STOVE 独立端和 Steam 窗口开始，验收正常权限、100% / 125% 缩放、普通和最大化窗口、首次有效抓帧、有遮挡的无消费商店拖拽和退出后边框、位置、最大化还原。补测大屏、负坐标多屏、拒绝权限、重启恢复及持续性能，记录实际覆盖范围。
- 单独在助手接管后切换游戏显示模式。若切换发生于同一窗口且所有观察量均与助手的无边框状态相同，当前快照不能辨别，不能将来源记录当成始终未切换的证据。该情况须实机判定，无法排除时由维护者裁决，不据当前离线检查发布。
