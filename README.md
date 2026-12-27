<div align="center">

<img src="desktop_qt/assets/brand/arky-logo-256.png" alt="亚卡助手图标" width="112">

# 亚卡助手

**《第七史诗》自动化助手 · v0.1.8**

让重复的日常交给亚卡，把~~游戏~~打铁的乐趣留给自己。

[![Release](https://img.shields.io/github/v/release/Kangkangnice/epic7-arky-assistant?label=release)](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)
[![Windows](https://img.shields.io/badge/platform-Windows-blue)](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![QQ 交流群 173919378](https://img.shields.io/badge/QQ%20群-173919378-blue)
[![GitHub Stars](https://img.shields.io/github/stars/Kangkangnice/epic7-arky-assistant?style=social)](https://github.com/Kangkangnice/epic7-arky-assistant/stargazers)

**[下载最新版免安装包 · Windows x64](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)**　·　[快速开始](#快速开始)　·　[界面预览](#界面预览)　·　[PC 端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f)　·　[模拟器端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc)

</div>

亚卡助手可以按你安排的顺序执行《第七史诗》日常任务。你可以分开设置每项任务的次数和资源上限，运行时查看进度，结束后逐项核对结果。安卓模拟器与 PC 客户端共用一个 Windows 下载包。

## v0.1.8 更新内容

- 提升秘密商店刷书签速度，并提高可配置次数上限。
- 支持模拟器窗口最小化运行。
- 优化环境检测速度及模拟器兼容性，无需提前选择 PC 或模拟器。
- 增强模拟器国际服的识别兼容性。
- 修复英雄合成、装备制作、迷宫、月塔等路线的已知问题。
- 优化悬浮窗及后台连点器。
- 新增匿名使用数据统计能力（当前仅供维护者受控测试，正式采集尚未启用）。

## 快速开始

### 下载与运行

1. **下载并解压。** 使用 64 位 Windows 10 或 11，下载 [最新版 Windows x64 免安装包](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)。完整解压到新文件夹，双击其中的 `ArkyAssistant.exe`。无需安装 Python。首次启动时阅读「使用须知」并确认。
2. **打开游戏。** 游戏语言设为简体中文，同一端只保留一个游戏实例。常规日常从大厅开始。重复刷图和活动剧情需单独启动，起点见[使用手册](docs/USER_GUIDE.md#2-选择任务)。
3. **检测环境。** 在「任务中心」直接点击「检测环境」，助手自动发现游戏。仅当 PC 与模拟器各运行一个游戏实例时，按提示选择要使用的一端。同一端有多个游戏实例时，关闭多余实例后重新检测。确认检测通过且显示的客户端和游戏渠道符合预期；切换客户端后重新检测。
4. **安排任务。** 按希望执行的顺序勾选，核对左侧序号、执行次数及各项「设置」。首次运行尤其要确认生命之叶上限、竞技场购旗和装备处理方式，再点「开始任务」。
5. **查看结果。** 在「运行日志」查看完成量、耗时和停止原因。需要中断时点「安全停止」或长按 `P`，等界面确认后再操作游戏。

**从旧版升级**

- v0.1.6 及以上带一键更新的版本：结束任务后，在「任务中心」点「检查更新」，确认「立即更新」即可。
- v0.1.5 或没有更新按钮的早期 v0.1.6：从 [GitHub 正式发行](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest) 下载最新 ZIP，完整解压到新目录，不覆盖旧文件。打开新版后在「关于」确认版本，再检测环境。

同一 Windows 用户下，任务勾选、次数等保存在程序目录之外，不需要重新配置。自动更新只读取本项目的 GitHub 正式发行，同版本重打不触发自动更新。详见[备份与回退](docs/USER_GUIDE.md#一使用前准备)。

| 运行环境 | 检测前准备 | 检测失败时 |
| --- | --- | --- |
| 安卓模拟器 | 推荐 MuMu、雷电，横屏 1920 × 1080、DPI 280，游戏在模拟器内前台运行 | 检查 ADB 本地连接和授权，重新检测；仍失败时[模拟器手册·报错反馈](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc#RW67dmJ6eofxIbxKTiacCTNGnBg) |
| PC 客户端试用 | Steam 或独立客户端使用普通窗口模式，保持窗口打开，游戏和助手权限一致 | 退出全屏，确认只打开一个游戏窗口，查看[PC 手册·环境检测](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f#L8WldmaGEo7lMTxodmCcM6jYnad) |

识别到模拟器不代表该版本的所有任务都已实测。请查看[环境兼容性](docs/ENVIRONMENT_COMPATIBILITY.md)和[各任务验收状态](docs/STATUS.md)。

## 界面预览

[![任务中心：检测环境、勾选任务并查看执行顺序](docs/images/app-preview.png)](docs/images/app-preview.png)

*任务中心界面示例（点击查看高清原图，具体控件以当前版本为准）。*

完整任务清单及各客户端的支持情况见[现状速查](docs/STATUS.md)。使用说明见 [PC 端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f)　·　[模拟器端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc)。

## 项目特色

- **任务编排**　可组合竞技场、骑士团捐赠、圣域收菜等日常，也可单独运行刷书签、剧情、远征、装备制作及批量养成任务。
- **进度与提醒**　悬浮窗口显示运行进度，可查看支线故事刷新倒计时及月光剧场免费观览状态，按需开启 QQ 消息通知或完成后关机。
- **窗口与操作**　桌面版 PC 默认后台抓图、点击和拖拽，正常运行时不移动系统鼠标。PC 游戏窗口不要最小化；模拟器窗口可最小化，游戏保持在模拟器内前台运行。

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

## 使用须知

- 目前模拟器端相对成熟，PC 客户端仍在持续优化中。
- 本项目免费开源，请合理使用，相关风险由使用者自行承担。

详细操作说明、环境配置及常见问题请参阅 [PC 端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f)　·　[模拟器端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc)。

## 帮助与反馈

欢迎加入亚卡助手 QQ 交流群：**173919378**，交流使用心得、反馈问题或提出功能建议。

- 不清楚怎么使用？查看 [PC 端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f)　·　[模拟器端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc)。
- 遇到运行问题？查看 [PC 端报错反馈](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f#RiY9dlSbzoPE3Yx4dZPcdqmHnZf) 或 [模拟器端报错反馈](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc#RW67dmJ6eofxIbxKTiacCTNGnBg)，也可在 QQ 群或通过 [Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues) 反馈。

欢迎参与开发与贡献，详见[贡献指南](CONTRIBUTING.md)和[项目文档索引](docs/README.md)。

## 免责声明

本项目为个人维护的非官方开源工具，仅供学习与交流，与游戏开发商及运营方无关。使用第三方辅助工具可能违反游戏服务条款，存在账号处罚及资源损失风险，请自行了解相关规则并承担使用风险。

原创代码采用 [MIT License](LICENSE) 开源，游戏素材与第三方组件的权利及许可见[素材声明](NOTICE.md)。日志和诊断文件默认保存在本机，QQ 通知需主动配置，程序会查询 GitHub 发行版本以提供更新提示。为持续改进亚卡助手，我们会匿名统计任务使用情况、运行结果及环境类型，不收集游戏账号或个人身份信息。当前仅供维护者测试，默认关闭。隐私及安全反馈说明见[安全政策](SECURITY.md)。

---

<div align="center">

如果亚卡助手对你有帮助，欢迎点亮右上角的 ⭐ **Star**。

感谢每一位使用、反馈和参与开发的玩家！

</div>
