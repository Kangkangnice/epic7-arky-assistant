---
route: 12 月 5 日 PC 实机回归二次整改
status: in-progress
owner: Codex
started: 2026-12-06
next_step: 由维护者补录迷宫页底和强化石扣费前后帧，并复验远征待验阶段
---

# 12 月 5 日 PC 实机回归二次整改交付记录

分支 `fix/shared-pc-text-transitions`。本次使用原工作树和既有暂存区作为基线，测试以截图回放、输入替身、编排替身和离屏 Qt 为主。实机基准来自[原始方案及日志索引](2026-12-05-pc-live-regression-plan.md)。

## 1. 迷宫与宠物购买

- **基线反例**。宠物回店后只改商品行左侧像素，账本新增一件一般饲料。迷宫曾将购买按钮白字变少视为额度扣减。旧的友情点数全链回归把核销判断强制设为真。核对夹具发现 `buy_confirm.png` 实拍弹窗显示「传说装备强化石 / 247,500」，与 `shop.png` 首行「友情点数 / 18,000」不同，作为陌生确认框反例保留。
- **改动文件**。[共享同行核销](../../games/epic7/evidence/shop_purchase.py)复用限区文字和数字读取。两条路线确认前核对原商品、货币、价格与适用数量，提交后由[共享 Runner 等待](../../games/epic7/runner_base.py)有界取帧核对原行配额。路线保持各自可购范围、默认配置和记账。[迷宫实现](../../games/epic7/labyrinth_stone.py) · [宠物实现](../../games/epic7/pet_adoption.py)
- **动作和账面证据**。宠物 Runner 使用历史实拍 `3/3 → 2/3`，跨过残留确认窗、取图异常与旧值，记录开单和确认各一次、购入一次。迷宫使用历史店铺实拍与拼接的匹配确认和额度帧验证友情点数 `1/1 → 0/1`，随后仍可识别强化石候选。局部变色、按钮变暗、邻行变化与旧配额不会入账，陌生确认窗不会提交。超时保留待核账本及最后可用画面。[迷宫回归](../../tests/test_labyrinth_stone.py) · [宠物回归](../../tests/test_pet_adoption.py)
- **实机待验**。12 月 5 日缺迷宫强化石购买前、后同一商品的额度与扣费帧。宠物饲料结果为历史实拍离线结果，本轮原实机配置关闭了用品购买。

## 2. 迷宫扫描与停底

- **基线反例**。`shop_mostly_bought.png` 仅一块商品区变色，Runner 把它计作一次位移并在第三次尝试后离店。
- **动作和结论**。[迷宫 Runner](../../games/epic7/labyrinth_stone.py)直接滑动，单独记录滑动次数与同行锚点的同向位移。局部变色、零位移、单次位移后停滞、目标行被遮挡及到达尝试上限都无法证明已扫遍。没有经验证的页底锚点时，扫描未确认即结束动作链，保留商店现场。[回归](../../tests/test_labyrinth_stone.py) · [维护说明](../maintenance/labyrinth_stone.md)
- **实机待验**。缺能独立证实页底的原始素材。离线连续停帧维持未确认结论。

## 3. 骑士团库存与需求

- **基线反例**。待识别组件加尾零读成 `0`，本轮真实零库存帧的需求读不到。整屏缺字模时，旧实现仍按绿按钮提交。
- **动作和账面证据**。PC 旧数字组件返回完整读数或未知，同行限区完整文字独立核对持有和需求，能读出的字形用于核对。正式 1.2.3 OCR 在 20:55:38 PC 实拍读出持有 0、需求 1，下滑查找其他行。持有 10 保留前位，未知行和本人行没有提交授权，已经授权的其他行仍可支援，奖励抵达才入账一次。[数字识别](../../games/epic7/knights_support_digits.py) · [候选与账本](../../games/epic7/knights_donation.py) · [实拍回归](../../tests/test_knights_donation.py)
- **实机待验**。二次整改版本的正式支援闭环及更多数字变体。

## 4. 远征阶段

- **基线反例**。阶段一已选且三可用时会确认一，三未知且二可用时会选择二。另发现 `select-difficulty-3` 的转场会接纳仅阶段一可用的确认页，确认文字模板在按钮底色被压灰后仍能命中。
- **动作和结论**。从三向一查找，只有明确锁定才能回退。原目标等于已选槽和阶段标签且按钮启用才提交。选择及重试绑定原阶段，阶段未知、冲突或转场超时保留现场。PC 仅阶段一真实帧仍可确认。保留三优先、三锁后选二和既有双端接力。[阶段选择和转场](../../games/epic7/expedition.py) · [回放](../../tests/test_epic7_expedition.py) · [接力](../../tests/test_expedition_resume.py)
- **实机证据**。原版本的模拟器三阶段已有出战、结算、公开招募和返主页闭环。模拟器阶段一、真实阶段二及本次代码变更后的实机闭环待验。

## 5. 支线缓存

- **基线反例**。用开局账号查缓存，收尾重新识别后写另一名账号。未来一分的到期记录也会命中。
- **动作和结果**。在巡检入口取无输入探针帧，一次识别的身份用于查写。账号乙缓存缺失发起一次巡检，后续确认账号甲已有到期记录即直接取缓存。未识别账号使用独立的旧路径。缓存命中保持原读数时间，未来、缺失及坏时间都不能跳过。另起进程查到普通、到期和匿名档，24 小时整已过期。[正式入口](../../main.py) · [时间边界](../../core/countdown.py) · [编排回归](../../tests/test_daily_tasks.py) · [存档回归](../../tests/test_countdown.py)

## 6. 交易状态与结果卡

- **基线反例**。每日报告把已提交但回执未明记成失败。Worker 收到结构化待确认明细时，仍用退出码 1 显示「运行失败」。
- **动作和结果**。单路线与每日编排保留退出码 1，由结构化进度、明细和 Worker 将交易标为「待确认」，同时停止输入、后续路线与巡检。Qt 用例验证现场结果卡及旧存档恢复，显示已提交商品及未对账原因。共享关闭异常和扫描未确认分支不冒充交易。自然终点、部分完成、失败、用户停止和未执行由业务结论显示，保留世界首领 `battles_done` 既有账本。[编排](../../games/epic7/daily_tasks.py) · [Worker](../../desktop/worker.py) · [进度](../../desktop/run_progress.py) · [Qt 结果卡](../../desktop_qt/app.py)

## 验证记录

- 静态检查使用 `python -m ruff check .`、`python -m mypy --config-file auto_game_unified/pyproject.toml`、`git diff --check`。流程图用 `node docs/flowcharts/render.mjs --check` 核对 26 张图。
- 暂存区按原有状态保留。未运行真实游戏消费，无 Git 提交、推送、合并或发布。

### 定向回归与静态检查

- 使用工作区已有 Python 3.13 虚拟环境及仓库固定的 RapidOCR 1.2.3。运行 `python -m pytest -q --tb=short`，包含迷宫、宠物、骑士团、远征及接力、支线倒计时、每日编排、进度、Worker、Qt、企鹅、世界首领和主线共 17 个测试模块。**829 通过、3 跳过**，另有 223 个通过的子用例。定向日志（`../../runtime_logs/2026-12-06-remediation-targeted.log`）
- 确认按钮底色护栏加入后，单独运行 `pytest -q tests/test_epic7_expedition.py tests/test_expedition_resume.py tests/test_expedition_runner.py`，**84 通过、3 跳过**，另有 93 个通过的子用例。远征日志（`../../runtime_logs/2026-12-06-remediation-expedition.log`）
- 正式单路线 `run_mode` 的保留现场回归 3 项通过。覆盖交易回执未明、远征阶段与迷宫扫描证据不足、普通失败仍回家。
- Ruff 通过，mypy 28 个源码文件通过，`git diff --check` 无空白错误，流程图 26 张通过。已用 `tools/check.py --plan --files` 核对共享运行器的影响范围，审查过原暂存区的文档复审清单。影响范围（`../../runtime_logs/2026-12-06-remediation-check-plan.log`）
- 最终购物、视觉基线门禁和单路线收尾复测使用 `pytest -q tests/test_labyrinth_stone.py tests/test_pet_adoption.py tests/test_vision_baseline.py tests/test_home_return_failure.py`，**215 通过**，另有 6 个通过的子用例。购物复测日志（`../../runtime_logs/2026-12-06-remediation-shops.log`）

### 全量离线回归

- 首轮从仓库父目录运行 `python -m pytest -q -n 4 --dist loadfile --tb=short --durations=10 --basetemp <新目录> auto_game_unified/tests`，4148 通过、61 跳过、13 失败。补齐单路线结果的可选字段兼容，修正交易待确认和首领真实场次的旧断言，并登记已有首领奖励截图、修正原交接单的远征日志锚点。首轮日志（`../../runtime_logs/2026-12-06-remediation-full.log`）
- 使用首轮失败节点重跑，**13 全部通过**。世界首领的双端 Runner 回放均为两场实际结算并达到自然终点。复测日志（`../../runtime_logs/2026-12-06-remediation-rerun.log`）
- 修正后加 `--ff` 重跑整套测试，退出码 0。**4163 通过、61 跳过**，另有 1343 个通过的子用例。最终全量日志（`../../runtime_logs/2026-12-06-remediation-full-final.log`）
