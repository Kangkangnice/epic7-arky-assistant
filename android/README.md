# 亚卡助手 Dev

仅用于 #136 第一阶段，实机待验。Windows 继续控制 PC 和安卓模拟器。此包只调用现有手游公共导航和回厅判据，禁止领奖。独立应用 ID 为 `dev.arky.phase1`。

## 构建和离线检查

仓库目录名为 auto_game_unified。在仓库根目录使用 JDK 17、Gradle 8.10.2、Android SDK 35、Build Tools 35.0.0。ANDROID_HOME 指向 SDK。ARKY_PYTHON 指向项目 Python 3.13 环境，PYTHON310 指向 Python 3.10，后者做离线回放时需装 numpy 1.26.2、opencv-python 4.5.5.64。APK 使用 Chaquopy 提供的 ARM64 OpenCV 4.5.1.48。不要用桌面加载结果推断手机依赖可用。

~~~powershell
gradle -p android clean assembleDebug testDebugUnitTest
$apk = 'android/build/outputs/apk/debug/ArkyDev-debug.apk'
& $env:ARKY_PYTHON android/resources.py $apk
& $env:PYTHON310 -X utf8 -I android/replay.py $apk
~~~

构建从当前工作树导入导航，取实际导入模块及 Git 跟踪的生产图。验收使用干净提交。检查会比对 APK 内每张图的路径与内容，并从临时解包副本移除一张图验证拒绝。回放从 APK 读取 Python 与原图，只有测试帧来自仓库。

## 指定手机

仅限持机人确认的 Android 11 以上（含 11）ARM64 手机、主用户、国服官方包。先核对型号、序列号、可用空间、游戏版本和独占控制。手机无线调试配对并启动 Shizuku，持机人自行登录游戏。停止其他控制端。仅在确认目标后把以下两个参数替换为 USB 设备列表中的值。

~~~powershell
& "$env:ANDROID_HOME/platform-tools/adb.exe" devices -l
& $env:ARKY_PYTHON android/install.py '手机序列号' 'model字段值'
~~~

先检查未授权时禁止运行，再连接并授权。打开独立屏，待游戏加载后执行只读检查。预览仅供观察，不转发触摸。若登录态没有保留、游戏没有进入独立屏、系统不提供目标窗口或定向输入，停止并记录，禁止改点主屏。确认大厅和控件后断开 USB、电脑 ADB 和镜像，保持网络和手机服务。点击开始，查看每步画面和转场记录。再次只读检查后启动，另验中途停止、切应用、撤销授权和关闭独立屏。停止后不应补点。若停在中间页，需持机人恢复大厅后重新检查。不要保存包含账号的画面。未验证锁屏、后台长时间运行或其他渠道。
