<div align="center">

<img src="desktop_qt/assets/brand/arky-logo-256.png" alt="亚卡助手图标" width="112">

# 亚卡助手

**《第七史诗》自动化助手**

让重复的日常交给亚卡，把~~游戏~~打铁的乐趣留给自己。

[![Release](https://img.shields.io/github/v/release/Kangkangnice/epic7-arky-assistant?label=release)](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)
[![Windows](https://img.shields.io/badge/platform-Windows-blue)](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![QQ 交流群 173919378](https://img.shields.io/badge/QQ%20群-173919378-blue)
[![GitHub Stars](https://img.shields.io/github/stars/Kangkangnice/epic7-arky-assistant?style=social)](https://github.com/Kangkangnice/epic7-arky-assistant/stargazers)

[项目特色](#项目特色) · [界面预览](#界面预览) · [快速下载](#下载与运行) · [使用手册](docs/USER_GUIDE.md)

</div>

亚卡助手是一款免费开源的《第七史诗》自动化脚本，支持 PC 客户端与安卓模拟器，涵盖日常任务、资源刷取、剧情推进及批量养成等功能。

## 项目特色

### ☕ 轻松省心

- **日常减负**：减少繁琐的重复操作，适合时间有限的上班族和不想手动清理日常的玩家。
- **刷新提醒**：自动记录支线故事刷新倒计时及月光剧场免费观览状态，减少周期性任务和免费资源的遗漏。
- **进度可视**：通过悬浮窗口查看任务进度，运行结束后提供详细的结果统计。
- **便捷挂机**：支持 QQ 消息通知及自动关机，无需时刻守在电脑前。

### 🎯 灵活自由

- **自由编排**：按需组合任务，自定义执行顺序，既可一键清理日常，也可单独执行指定任务。
- **个性化设置**：支持运行次数、竞技场对手偏好、资源消耗等设置，适应不同玩家的游戏习惯。
- **任务接续**：部分任务支持从当前游戏页面继续执行，中途打断后无需从头再来。

### 📦 功能丰富

- **日常任务**：涵盖竞技场、世界首领战、骑士团捐赠、社区签到、迷宫强化石、圣域收菜等日常内容。
- **多样玩法**：支持刷书签、主线推进、支线故事、月光剧场、远征、月塔、装备制作及批量养成等多种游戏场景。

### 🖥️ 广泛兼容

- **多端适配**：安卓模拟器推荐雷电、MuMu，PC 客户端可试用。具体版本及连接方式见[环境兼容性](docs/ENVIRONMENT_COMPATIBILITY.md)。
- **非前台运行**：游戏窗口无需始终置顶，可在运行任务的同时使用电脑。游戏窗口需保持打开，**不要最小化**；PC 客户端部分操作仍需使用前台或鼠标。

## 界面预览

[![任务中心：选择运行环境、勾选任务并查看执行顺序](docs/images/app-preview.png)](docs/images/app-preview.png)

*新版任务中心（源码界面预览，点击查看高清原图）。*

<details>
<summary>查看运行日志与结果示例</summary>

[![运行日志：查看各项任务的完成状态、轮次与用时](docs/images/run-results.png)](docs/images/run-results.png)

*新版运行日志（演示数据，点击查看高清原图）。*

</details>

完整任务清单及各客户端的支持情况见[现状速查](docs/STATUS.md)。

## 快速开始

### 下载与运行

从[正式发行页](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)下载 Windows x64 版本。PC 客户端与安卓模拟器共用同一个软件包。测试用户请使用维护者提供的对应版本文件，在「关于」页核对版本和构建信息。

**v0.5.0 候选版**　安装版运行 `亚卡助手-安装版-0.5.0.exe`。免安装版将 `ArkyAssistant-v0.5.0-win-x64.zip` 完整解压到新文件夹，再双击 `ArkyAssistant.exe`。两种方式任选一种。升级前先退出旧版，详见[升级说明](docs/USER_GUIDE.md#一使用前准备)。

- **连接游戏**　支持按模拟器品牌查找连接工具。自动检测失败时，可按[连接步骤](docs/USER_GUIDE.md#1-检测环境)指定安装目录。Steam 和独立客户端共用 PC 入口。
- **进入任务**　大厅左栏的圣域、秘密商店和活动入口按图标或文字定位。竞技场快速开战遇到购旗弹窗时，按购旗设置处理，避免反复点击开战。
- **停止与资源设置**　本次任务设置损坏时会提示重新确认。停止信号写入失败可重试，PC 后台点击失败会提示异常，处理方法见[常见问题](docs/TROUBLESHOOTING.md#一常见问题)。

<details>
<summary>从源码运行（适合有 Python 基础的用户）</summary>

安装 Git 和 Windows x64 Python 3.13.14（项目统一版本见 [.python-version](.python-version)），在 PowerShell 中执行：

```powershell
git clone https://github.com/Kangkangnice/epic7-arky-assistant.git auto_game_unified
py -3.13 -m venv auto_game_unified\.venv
.\auto_game_unified\.venv\Scripts\python.exe -c "import sys; from pathlib import Path; assert '.'.join(map(str, sys.version_info[:3])) == Path('auto_game_unified/.python-version').read_text(encoding='utf-8').strip(), sys.version"
if ($LASTEXITCODE -ne 0) { throw 'Python 版本不符，请使用固定版本新建独立环境' }
.\auto_game_unified\.venv\Scripts\python.exe -m pip install -r auto_game_unified\requirements.txt
.\auto_game_unified\.venv\Scripts\python.exe -u -m auto_game_unified.desktop
```

请保留仓库目录名称 `auto_game_unified`，并在其父目录执行上述 Python 命令。

</details>

### 使用方法

先把游戏停在所选任务要求的页面。常规任务从大厅开始，重复刷图和活动剧情需要单独启动。打开亚卡助手，在「任务中心」选择运行环境并点击「检测环境」，勾选任务后点击「开始任务」。运行异常时点击「安全停止」或**长按 `P` 键**停止。

运行环境、各任务的启动页面、设置项及常见问题详见[使用手册](docs/USER_GUIDE.md)。

### PC 客户端试用

试用请下载上面的 Windows 免安装版，在「关于」页核对版本。游戏设为简体中文、普通窗口模式，在助手内选择「PC 客户端」。任务起点、资源设置和诊断包导出见 [PC 客户端试用指引](docs/USER_GUIDE.md#pc-客户端试用)，各路线的实机验收状态见[现状速查](docs/STATUS.md)。

游戏与助手的启动权限必须一致。游戏以管理员身份运行时，助手也需右键选择「以管理员身份运行」；两者权限不一致时，系统会拦掉键鼠输入，表现为检测环境不通过，或日志显示已点击而游戏无响应。助手不会自动请求管理员权限，采用哪种权限由游戏的启动方式决定。

## 使用须知

- 目前模拟器端相对成熟，PC 客户端仍在持续优化中。
- 本项目免费开源，请合理使用，相关风险由使用者自行承担。

详细操作说明、环境配置及常见问题请参阅[使用手册](docs/USER_GUIDE.md)。

## 帮助与反馈

欢迎加入亚卡助手 QQ 交流群：**173919378**，交流使用心得、反馈问题或提出功能建议。

- 不清楚怎么使用？查看[使用手册](docs/USER_GUIDE.md)。
- 遇到运行问题？查看[故障排查](docs/TROUBLESHOOTING.md)，也可在 QQ 群或通过 [Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues) 反馈（建议附上日志或脱敏截图）。

欢迎参与开发与贡献，详见[贡献指南](CONTRIBUTING.md)和[项目文档索引](docs/README.md)。

## 免责声明

本项目为个人维护的非官方开源工具，仅供学习与交流，与游戏开发商及运营方无关。使用第三方辅助工具可能违反游戏服务条款，存在账号处罚及资源损失风险，请自行了解相关规则并承担使用风险。

原创代码采用 [MIT License](LICENSE) 开源，游戏素材与第三方组件的权利及许可见[素材声明](NOTICE.md)。日志和诊断文件默认保存在本机，QQ 通知需主动配置，程序会查询 GitHub 发行版本以提供更新提示。隐私及安全反馈说明见[安全政策](SECURITY.md)。

---

<div align="center">

如果亚卡助手对你有帮助，欢迎点亮右上角的 ⭐ **Star**。

感谢每一位使用、反馈和参与开发的玩家！

</div>
