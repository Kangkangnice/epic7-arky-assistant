# 亚卡助手 Dev

仅用于 #136 第一阶段，实机待验。Windows 继续控制 PC 和安卓模拟器。此包只调用现有手游公共导航和回厅判据，禁止领奖。独立应用 ID 为 `dev.arky.phase1`。

## 构建和离线检查

仓库目录名为 auto_game_unified。在仓库根目录使用 JDK 17、Gradle 8.10.2、Android SDK 35、Build Tools 35.0.0。ANDROID_HOME 指向 SDK。ARKY_PYTHON 指向项目 Python 3.13 环境，PYTHON310 指向 Python 3.10，REPLAY_PYTHON 指向离线回放 Python 3.10（缺省用 PYTHON310），回放环境需装 numpy 1.26.2、opencv-python 4.5.5.64。APK 使用 Chaquopy 提供的 ARM64 OpenCV 4.5.1.48。不要用桌面加载结果推断手机依赖可用。

~~~powershell
gradle -p android clean assembleDebug testDebugUnitTest
$apk = 'android/build/outputs/apk/debug/ArkyDev-debug.apk'
& $env:ARKY_PYTHON android/resources.py $apk
& $env:REPLAY_PYTHON -X utf8 -I android/replay.py $apk
~~~

构建从当前工作树导入导航，取实际导入模块及 Git 跟踪的生产图。验收使用干净提交。检查会比对 APK 内每张图的路径与内容，并从临时解包副本移除一张图验证拒绝。回放从 APK 读取 Python 与原图，只有测试帧来自仓库。

assembleDebug 会执行 JVM 输入测试、包内重复路径与共享源码检查、图片比对和独立落点回放。回放只在点击命中当前画面的预期区域后推进，还检查错误页面、未转场、提前回厅和弹窗。实际匹配使用现有手游策略，日志标识为 android。

## 指定手机

仅限主用户、国服官方包、Android 11+ ARM64 和 4 KB 内存页。当前原生库不支持承诺 16 KB 兼容，部署和应用入口都会拒绝。输入还要求 Android 13+、支持传入 Context 的 Shizuku 用户服务、shell 身份和按 UID 定向派发。厂商系统可能拒绝建屏、启动、窗口查询或定向派发。失败后停止，不改用主屏。

仅在持机人指定一部 USB 手机后使用。先核对型号、系统、游戏版本、可用空间与独占控制。用本地 USB 行的序列号、model 字段、留档 APK 路径和独立记录的 SHA-256 替换参数。不要把配对码或序列号写进报告。

~~~powershell
& "$env:ANDROID_HOME/platform-tools/adb.exe" devices -l
& "$env:ANDROID_HOME/platform-tools/adb.exe" -d shell getconf PAGE_SIZE
& $env:ARKY_PYTHON android/install.py '手机序列号' 'model字段值' '已审查的APK路径' '验收记录中的SHA256'
~~~

1. 首轮只验证安装和加载。启动手机本地 Shizuku 后，打开亚卡助手 Dev，先拒绝再授权连接，记录服务与 Python、NumPy、OpenCV 版本。USB 仅用于部署。
2. 只读阶段由持机人确认登录状态。授权服务创建 1920×1080、280 dpi 独立屏并指定屏启动国服，核对非零屏号、唯一窗口和游戏 UID。等待游戏加载后点“只读检查大厅”。核对预览颜色、边角、主屏未被接管。黑屏、登录、公告或确认框一律停止，记录脱敏事件。
3. 独立复验放行并取得单独授权前，禁止人工模式及开始导航。人工模式会把本人对预览的单击转发到独立屏，和导航互斥。仅供本人处理公告、登录或中断恢复，不能输入密码或处理系统弹窗。发现风险立即停止。完成后点停止，等任务退出，再只读检查。禁止领奖、购买、消费、合成、战斗。
4. 获准导航后断开 USB、电脑 ADB 和镜像，保留手机网络和本地授权。逐步比对大厅、快捷菜单、成就、快捷菜单、大厅与四次输入回执。另测中断、切屏、撤权、断连和重连。停止请求需等待服务收尾确认，失败须关闭独立屏。记录最后一次动作和后续有无补点。

窗口检查依赖系统提供的文本快照，系统定向输入限制接收 UID，无法原子锁定同一 UID 内的窗口。离线用例不能证明真机上没有时序差异。未验证其他渠道、锁屏或长期后台运行。
