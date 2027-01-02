<div align="center">

<img src="desktop_qt/assets/brand/arky-logo-256.png" alt="亚卡助手图标" width="112">

# 亚卡助手

**《第七史诗》自动化助手 · 最新正式发行 v0.1.11**

让重复的日常交给亚卡，把~~游戏~~打铁的乐趣留给自己。

[![Release](https://img.shields.io/github/v/release/Kangkangnice/epic7-arky-assistant?label=release)](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)
[![Windows](https://img.shields.io/badge/platform-Windows-blue)](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![QQ 交流群 173919378](https://img.shields.io/badge/QQ%20群-173919378-blue)
[![GitHub Stars](https://img.shields.io/github/stars/Kangkangnice/epic7-arky-assistant?style=social)](https://github.com/Kangkangnice/epic7-arky-assistant/stargazers)

**下载最新版免安装包（Windows x64）：** [GitHub](https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest)　·　[百度网盘](https://pan.baidu.com/s/1CpcyCDHPp6YTLXT1l0uV_A?pwd=cgqf)（提取码：`cgqf`）

[快速开始](#快速开始)　·　[界面预览](#界面预览)　·　[PC 端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f)　·　[模拟器端使用手册](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc)

</div>

亚卡助手可以按你安排的顺序执行《第七史诗》日常任务，支持 PC 客户端与安卓模拟器，共用一个 Windows 下载包。

## v0.1.11 更新内容

- 修复国内网络下的一键更新：优先使用国内下载源查询版本并下载完整安装包，国内源失败时回退 GitHub。
- 检查失败时显示对应来源和网络阶段，取消下载不会切换来源或启动安装。
- 已安装旧版且无法检查更新的用户，请先从上方下载最新版，完整解压到新文件夹，后续即可使用新版一键更新。

## 界面预览

[![任务中心：检测环境、勾选任务并查看执行顺序](docs/images/app-preview.png)](docs/images/app-preview.png)

## 快速开始

### 一、下载与运行

使用 Windows 10 / 11（64 位），下载上方的免安装包，完整解压到新文件夹。

| 运行端 | 环境配置 |
| --- | --- |
| PC 客户端 | Steam 或 STOVE，使用窗口模式，**游戏窗口不要最小化**。游戏以管理员身份运行时，助手也须以管理员身份运行。 |
| 安卓模拟器 | 横屏 1920 × 1080、DPI 280，开启 ADB 本地连接。修改显示设置后保存并重启模拟器。**模拟器窗口可最小化**，游戏保持在模拟器内前台运行。 |

### 二、开始任务

1. 打开游戏，使用简体中文。
2. 在助手「任务中心」点击**检测环境**，助手自动识别运行端。
3. 勾选任务，确认执行顺序、次数和资源消耗设置，点击**开始任务**。常规日常从大厅开始；单独运行的任务须先进入对应游戏页面。
4. 在「运行日志」查看结果。如需中断，点击安全停止或长按 `P`。

### 三、版本更新

已有一键更新功能的版本：在任务中心点击「检查更新」即可。

手动更新：下载最新版，**解压到新的文件夹**，不要覆盖旧目录。新版可继续读取同一 Windows 用户的既有任务配置。

## 项目特色

- **任务编排**：组合日常任务，或单独运行刷书签、剧情、远征及装备制作等任务。
- **进度与提醒**：悬浮窗查看进度，支持 QQ 结果通知、倒计时及完成后关机。
- **后台运行**：PC 后台抓图、点击和拖拽；模拟器可最小化。
- **兼容情况**：查看[当前源码的路线与验收状态](docs/STATUS.md)。开发中的功能可能尚未进入下载包；正式版本以[对应发行记录](https://github.com/Kangkangnice/epic7-arky-assistant/releases)为准。

## 帮助与反馈

QQ 交流群：**173919378**

- 遇到报错：[PC 端报错反馈](https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f#RiY9dlSbzoPE3Yx4dZPcdqmHnZf) · [模拟器端报错反馈](https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc#RW67dmJ6eofxIbxKTiacCTNGnBg)。
- 反馈问题或提出建议：[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。**提交前请先搜索是否已有相同问题或建议。**

## 开发与贡献

欢迎参与开发，详见[贡献指南](CONTRIBUTING.md)和[开发文档](docs/README.md)。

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

本项目为个人维护的免费开源工具，与游戏开发商及运营方无关。使用第三方辅助工具可能违反游戏服务条款，存在账号处罚及资源损失风险，请合理使用。

为持续优化亚卡助手，我们会以匿名方式统计任务使用情况及运行结果，不收集游戏账号或个人身份信息。

原创代码采用 [MIT License](LICENSE)，游戏素材权利归原权利人所有。详见[素材声明](NOTICE.md)与[安全政策](SECURITY.md)。

---

<div align="center">

如果亚卡助手对你有帮助，欢迎点亮右上角的 ⭐ **Star**。

感谢每一位使用、反馈和参与开发的玩家！

</div>
