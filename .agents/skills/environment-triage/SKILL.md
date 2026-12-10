---
name: environment-triage
description: Diagnose Arky Assistant environment detection, PC client identity, emulator ADB discovery, connection and capture failures from an actual diagnostic package.
---

# 环境故障排查

以 [现行排查流程](../../../docs/INCIDENT_TRIAGE.md) 和 [环境兼容性](../../../docs/ENVIRONMENT_COMPATIBILITY.md) 为唯一业务依据。

1. 保留原包；使用 `python -m auto_game_unified.tools.triage_report <zip>`。环境包、旧环境包和任务包分别判读；不执行包内代码。
2. 核对故障发生时构建编号、源码提交、后端、检测 ID、时间和错误码。导出身份不代替故障身份，旧版本未确认就标未知。
3. 读第一失败阶段及候选拒绝依据；区分观察、推断、未执行、缺证。重试计数不是用户数或故障率。重复检测 ID 去重。
4. 按真实版本读取源代码与相应测试；无法确认版本则先补环境包或实机取证。不得仅靠文案、同行支持表或任务栏标签推测根因。
5. 修改前写复现与反例；不放宽游戏身份、实例唯一性、视觉阈值或资源规则；不自动重启共享服务。实机输入须明确授权。
6. 输出：发生时身份、第一失败阶段、直接证据、缺失证据、可复现原因、最小修复、实际验证与待验范围。无证据不宣称解决。
