# 环境兼容性与验收边界

候选发现规则不是已支持声明。真实放行仍取决于唯一游戏实例、有效包名与进程身份、画面和输入契约；路线支持范围见 [现状](STATUS.md)。所有模拟器共用标准 ADB 传输与业务层，PC 共用既有 GDI/输入。未知环境不自动放宽。

## 模拟器发现与连接

| 环境 | 发现依据 | 验收边界 |
| --- | --- | --- |
| 雷电 3/4/9/14 | dnplayer、VBox 进程、相对 ADB 路径；list2 运行实例 | 不按版本声称实机通过；原雷电环境回归必验 |
| MuMu 6/X/12 | 旧版进程、adb_server.exe、.nemu 转发；邻近 MuMuManager | 按具体版本留证 |
| MuMu NX | NxDevice 与 nx_main 路径、MuMuManager JSON | 真实动态端口待验 |
| 蓝叠 4/5 国内及国际版/Hyper-V | HD-Adb.exe、进程及注册表 UserDefinedDir、bluestacks.conf | 旧版与 Hyper-V 真实差异待验 |
| 夜神 32/64 位 | nox_adb.exe、.vbox 转发 | 待验 |
| 逍遥 | adb.exe、.memu 转发 | 待验 |
| 腾讯应用宝电脑版（Androws） | 注册表 InstallPath/Version、版本化 ADB 路径、本机监听 | 待验 |
| Android Studio AVD | QEMU 进程及 Platform Tools 路径、已有 ADB 设备 | 待验 |
| ModAVD、Google Play 游戏开发者版 | 手动指定本机服务端口、ADB 路径及设备地址 | 不自动声称支持；真实独立服务待验 |
| GameLoop 与其他环境 | 通用 PATH、安装根、已有设备或手动连接 | 无可靠专属规则，不盲连 |
| WSA / Google Play 游戏玩家版 | 不做专项发现 | 不承诺支持 |

自动连接只尝试已知进程实际拥有的本机监听端口，有界且复查游戏身份；有配置证据的端口优先；仅查询本轮存在合格本机监听端口的厂商配置，不减少合格端口的验证范围。应用宝仅采用注册表安装根内进程拥有的文档端口 5555。未授权、离线、连接异常按实际证据报告；默认不主动重启共享服务。引导式连接按品牌查找对应厂商的连接工具，或在用户选定的安装目录内有限查找已知 ADB 文件名；品牌与目录不是设备身份依据，所有候选仍走同一游戏唯一性与画面验证。高级设置及未绑定的连接配置仅允许手动本机地址或 emulator 编号，并要求同时指定 ADB 程序。已绑定连接保留实际发现的设备编号，仍须重新验证游戏身份；配置字段本身不代表已验证。显式服务端口不等同于设备端口。指定设备未连接、离线或未授权时按该设备状态报告，不改选其他游戏实例。

启动复检使用已确认连接，Worker 重新验证设备号、包名和已取得的安卓启动身份；仅游戏包名、PID 和有效非空启动 UUID 同时一致时合并设备别名，并优先保留已选别名；无法验证身份时不合并候选。已确认启动身份变化或无法再次读取时阻止，要求重新检测。首次无法读取时明确记录缺证，保留设备号与包名验证。运行期仅恢复目标，并复核已确认启动身份与游戏 PID。启动身份摘要只在当前连接参数中传递，不写入诊断或用户会话；证据仅记录可读取、是否匹配。它不是永久物理设备身份证明，服务端版本冲突的实际副作用仍须实机核对。

## PC 客户端

| 客户端 | 当前身份规则 | 边界 |
| --- | --- | --- |
| 既有独立客户端 | epicseven.exe 与「第七史诗」精确匹配 | 保持原放行、尺寸和权限契约，回归必验 |
| Steam | EpicSeven_Steam.exe 为观察候选 | 未取得实际 HWND 所有权、标题与输入证据前不放行 |

窗口候选只采集相关进程名、标题、客户区、窗口类及状态；不采集无关窗口，不对未验证身份的候选执行输入或校准。

## 来源与持续维护

- [MaaFramework Windows 发现](https://github.com/MaaXYZ/MaaFramework/blob/52fbc7384f431d6490fafab71d04e60b785c1be9/source/MaaToolkit/AdbDevice/AdbDeviceWin32Finder.cpp)
- [ALAS 模拟器发现](https://github.com/LmeSzinc/AzurLaneAutoScript/blob/4c00b7dbd68a9be8c88679e5f6c2e370b4bb27b5/module/device/platform/emulator_windows.py)
- [MAA Windows 兼容清单](https://docs.maa.plus/zh-cn/manual/device/windows.html)
- [M9A 连接说明](https://github.com/MAA1999/M9A/blob/3aabaf91d76f12daa24a2b0fcedece2c71057d82/docs/zh_cn/manual/connection.md)

独立实现可观察的文件名、布局和接口事实，不直接引入 MaaFramework 原生依赖。每周 GitHub 上游巡检比较五个固定文件的 blob SHA，只输出待审核链接；未审阅的变化不得自动入库、执行或下发。若引入第三方代码/组件，应先核对许可、工件体积、速度与失败隔离。当前不承诺任何尚无本项目真实验收证据的新环境。

## 实机验收

按 [实机验证](howto/live_verification.md) 使用实际候选工件，在独立目录逐个环境保存环境诊断包、构建身份、具体客户端版本、权限与分辨率；检查首次检测、复检、抓帧和经授权的无资源输入/安全停止。离线 mock 和打包冒烟不能替代这些证据。未测试项标待验，不计入成功率。
