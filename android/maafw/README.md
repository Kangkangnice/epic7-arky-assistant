# 亚卡只读验证包

仅供开发。使用 [MaaFwApp v0.4.2](https://github.com/Aliothmoon/MaaFwApp/tree/ef25bedca10785e446d8c2d891390f23d6019df6) 的独立包名 `com.aliothmoon.maafw.arkyprobe.dev`。仅打包一个自定义动作。它向当前任务已绑定的控制器请求原尺寸画面，再调用公共 Runtime、手游匹配器和大厅判断。截图失败、停止或断连即退出。识别成功只说明本次画面符合大厅证据，未证明窗口身份或采集时间。

不配置 StartApp、点击、滑动、返回、领取、购买或重试。没有游戏进入独立屏时，任务会拒绝空画面。官方宿主仍有手动预览、授权和服务入口，不能把任务只读当作宿主输入隔离。禁止据此开放实操。先在非游戏环境验证手机实际版本、独立屏、停止、撤权、预览入口和画面时效。后续启用启动动作前还需处理宿主可能强停其他屏上应用的问题。

## 本机回放

使用仓库指定的 Python 及 Windows 依赖，从 `auto_game_unified` 目录执行。MaaFramework 6.0.0 的客户端与独立 Agent 子进程只接收测试图片，未连接 ADB。两次任务分别给大厅和快捷菜单，预期成功和失败，各一帧、零输入。判页不通过时检查打包内容和识别依据，禁止以调整阈值掩盖差异。

```powershell
python -B android/maafw/stage.py
python -m pytest -q tests/test_maafw_readonly.py
Push-Location ..
python -B -m auto_game_unified.android.maafw.replay
Pop-Location
```

生成目录为本目录下的 `build/pi`。脚本只复制当前工作树的公共模块和 Git 跟踪的手游原图，不把回放图片或 Windows 入口装入包。发现旧文件时先核对目录内容。

## ARM64 构建

在仓库外单独检出上述宿主提交，按[上游接入说明](https://github.com/Aliothmoon/MaaFwApp/blob/ef25bedca10785e446d8c2d891390f23d6019df6/INTEGRATION.md)准备 JDK 17、SDK 37.0、构建工具 36.0.0、CMake 3.22.1 和 NDK 28.2.13676358。在宿主的 `local.properties` 内设置 `build.debugAbi=arm64-v8a`、`build.releaseAbi=arm64-v8a` 和 `build.ndkVersion=28.2.13676358`。保留上游 AGPLv3 许可，公开分发前另行复核源码提供及依赖许可。

下面假设两个 Git 工作树相邻，当前位置为亚卡仓库。用项目虚拟环境的 python。用上游脚本组装运行包，固定 [OpenCV 安卓候选](https://pypi.org/project/opencv-python-android/4.10.0/) 的精确摘要。它使用稳定 ABI，仍需 ARM64 实际导入验证。

```powershell
$env:PI_PROFILE = (Resolve-Path android/maafw/profile.yaml).Path
$env:ARKY_AGENT_DIR = (Join-Path (Resolve-Path ..).Path 'runtime').Replace('\','/')
Push-Location ../host
python scripts/setup_maa_framework.py --tag v6.0.0 --abi arm64-v8a
$wheel = 'opencv_python_android-4.10.0-cp38-abi3-android_24_arm64_v8a.whl'
$release = Invoke-RestMethod 'https://pypi.org/pypi/opencv-python-android/4.10.0/json'
$asset = $release.urls | Where-Object filename -eq $wheel
Invoke-WebRequest -Uri $asset.url -OutFile "../$wheel"
if ((Get-FileHash "../$wheel").Hash -ne 'ba2d98143f600ad8f036137df50eea00d141d8fe2152fe1340e15ac7b4bead16') { throw 'OpenCV SHA-256' }
python scripts/build_agent_bundle.py --out $env:ARKY_AGENT_DIR --require (Resolve-Path "../$wheel").Path --no-deps
if ($LASTEXITCODE) { throw 'Agent bundle' }
.\gradlew.bat :app:assembleDebug
Pop-Location
```

官方 Agent Core 标签为 `3.13.15-maafw6.0.0`，内置 NumPy 2.3.2。与桌面 Python 3.13.14、NumPy 2.4.6、OpenCV 4.11 存在差异。启动日志输出实际版本。保持业务和模板同源，不降级桌面依赖。

在亚卡仓库的父目录执行 `python -B -m auto_game_unified.android.maafw.replay <APK路径>`。先检查运行包架构、模板及业务字节，再解出 APK 内的资源进行 Windows SDK 回放。手机加载、颜色、独立屏、触摸和整条导航均需另验。
