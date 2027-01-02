---
topic: cnb-release-mirror
when: 维护者准备同步 GitHub 正式发行包至 CNB 或排查镜像同步故障时
last_verified: 2026-12-29
review_when: CNB 计费或 API、发布权限、工作流触发方式、发行附件命名或验证边界变化
---

# CNB 国内安装包镜像（维护者流程）

## 范围

GitHub 是正式构建与发布源；项目自己的 CNB 社区版公开仓库 `Kangkangnice/epic7-arky-assistant` 是可信国内发行镜像，复制同一正式 Windows x64 ZIP 及对应版本清单，不重新打包、不修改 GitHub Release。客户端只访问这两个官方源，不需要玩家的帐号、令牌或 VPN。

CNB 免费对象存储配额为顶级组织共享的 100 GiB；当前定价未列下载流量计费。保持免费社区版且不绑定腾讯云预算，不自动调用购买/绑预算接口。定价可变，维护者检查配额与政策。详见 [腾讯云计费](https://cloud.tencent.com/document/product/1785/116265) 和 [协议](https://docs.cnb.cool/zh/saas/terms.html)。

## 一次性准备

- 目标公开仓必须已初始化 main。仅使用仓库/发行权限最小的 CNB 令牌（优先 repo-release:rw），由维护者在 GitHub Actions 的 Secret 中保存 `CNB_TOKEN`，不提交、不写日志。不需要第三方仓库访问授权。令牌实际授权范围与接口兼容性需用测试仓或正式试传确认。
- 同步工作流仅对指定 GitHub 仓库运行。PR/普通推送不触发它；手工触发仅允许 main。
- 首次试传任何公开链接前核验 CNB 网站权限、免费预算未绑定、准确 tag、附件名、字节大小、SHA-256。若已有试点预发布或草稿附件（包括同 tag），不覆盖、不删除，由维护者明确核对后决定。

## 每次发版

`.github/workflows/cnb-release-mirror.yml` 在正式 Release 的 `published` 事件后执行；草稿和 prerelease 不同步。GitHub REST 确认准确 tag 与唯一上传的 ZIP，校验官方 SHA-256 和文件大小，再创建 CNB 草稿、预签名直传（不将 API Token 发往对象存储）、确认 ZIP 和 `arky-update-manifest.json` 两份附件。清单来自已核验的 GitHub 正式发行信息，包含项目、tag、发行说明、ZIP 名称、大小、SHA-256；依赖官方 CNB 仓库和 HTTPS 信任，不另引入签名密钥。公开准确 tag 后，不带账户凭据再次完整下载两份附件并核验大小及 SHA-256。两者验收通过且 GitHub 仍将该 tag 视为最新正式版才提升 CNB Latest。

现有正式同 tag 附件只做公开下载复核，不覆盖。没有版本清单的历史发行仍可手动下载，客户端查询回退 GitHub，不追溯修改历史正式包。现有未发布草稿含附件则停止，避免模糊重试。上传或发布响应不确定时先查看准确 tag，不盲目覆盖。若镜像失败，GitHub 发布保持成功；不要公布未经完整验收的 CNB 链接，保留 GitHub、百度网盘入口。未发布草稿可作为修复材料，脚本不自动删除。

若未来发布器改用 GitHub Actions 的默认 `GITHUB_TOKEN` 创建 Release，GitHub 刻意不触发后续同仓库工作流；必须在发布器内直接调用此脚本/复用同步 job，或显式 workflow_dispatch，不能假定 `published` 事件总会触发。旧 tag 中尚未有本工作流的版本亦使用手工触发。

手工在 Actions → CNB release mirror → Run workflow，选择 main，填写**完整** GitHub tag（包括同版补发后缀），默认 check_only=true，只下载核验官方 ZIP，不调用 CNB；明确关闭 check_only 才写入。手工补发不自动提升 Latest，以免历史版誤替换新版。

客户端启动提醒与手动检查共用版本查询：先访问 CNB 的固定 Latest 清单地址。国内查询和下载均显式直连，不继承 Windows 全局代理；直连连接失败且系统代理已设置时才尝试系统代理，用户取消不重试。CNB 缺失、网络异常、非法格式等则查询 GitHub API，后者保留系统代理设置。两源均失败时手动检查显示对应来源和阶段；启动提示不阻断程序。正式 ZIP 仍检查大小、SHA256、候选包及现有安装保护，失败回退 GitHub 下载。旧版客户端仍使用旧的版本查询；无法访问 GitHub 的旧用户需要先手动升级一次。每次候选或同步策略改变时核对实际 CNB Latest 清单和同名 ZIP 的公开下载；未验证的发行不能称为国内更新已验收。

## 验证

运行 `node tools/tests/cnb_mirror_release.test.mjs`（Node.js 20 或更新版），只用 Mock 输入，不实际访问网络或读取令牌。Python 定向门禁 `tests/test_cnb_release_mirror.py` 会实际调用同一 Node 测试；缺少 Node 时该测试失败，不跳过。官方 OpenAPI / CDN 实际响应、网络异常和配额状态仍需在首次受控的正式试传确认；未知 CDN host/响应字段保守失败，不放宽安全校验。

参考 [CNB 附件插件](https://cnb.cool/cnb/plugins/cnbcool/attachments)、[一条龙](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/blob/main/tools/ci/sync_github_release_to_cnb.py)、[NekoFin](https://github.com/lonzzi/nekofin/blob/main/.github/scripts/cnb-release.cjs)。
