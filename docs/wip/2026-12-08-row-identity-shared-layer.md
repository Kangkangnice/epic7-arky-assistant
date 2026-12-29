---
route: 视觉公共层（逐行控件身份判据上收与四条路线改造）
status: in-progress
owner: Codex（本机 agent）
started: 2026-12-08
next_step: 实机跑一轮骑士团捐赠与圣域收菜，确认「认不全就停」不会在正常页面误停；再决定骑士团 0.55 候选门槛是否需要按噪声底重定。
---

# 交接单：逐行控件的身份判据上收公共层 + 三条路线接线

> 评估结论与实测依据写在 [已完成的方案评审历史记录](https://github.com/Kangkangnice/epic7-arky-assistant/blob/476553855f98733b483fa5c82bbc8e7145b6154f/docs/wip/2026-12-08-row-identity-proposal.md)第十节，
> 机制边界写在 `docs/decisions/0009-universal-vision-contract.md` 的 2026-12-08 补记。
> 本文件只留**没有结案**的部分。

## 一、现在做到哪一步

按用户拍板（上收公共层 + 一次改造四条路线 + 认不全就停）实施完毕，代码在分支
`fix/row-identity-shared-layer`，**尚未提交**。

| 项 | 状态 |
|---|---|
| 共享入口 `shared_text.scan_repeated_by_literal` / `read_row_label` | 已落地，17 条正反回归全绿 |
| 骑士团支援行 | 已接共享入口（行为与路线内版本一致） |
| 圣域可领行 | 已接，fail-open → **认不全就停** |
| 宠物冷却行 | 已接，fail-open → **认不全就停** |
| 迷宫购买按钮 / 宠物商品名 | **未接**，实测判据不成立（见提案 10.2） |
| 定向门禁 | 改动文件全绿 |
| 全量离线套件 | **4324 passed / 74 skipped / 1357 subtests passed，1921.66 秒**；ruff + mypy 均通过（`tools/check.py --full`） |

**全部结论都是离线回放级，没有任何实机验证。**

## 二、已经改了什么

| 文件 | 改了什么 / 为什么 |
|---|---|
| `games/epic7/shared_text.py` | 新增 `RepeatedRowScan`、`scan_repeated_by_literal`、`read_row_label`。像素给位置、按钮文字给身份；`accept` 支持精确字符串与 `re.Pattern`（`fullmatch`）；去重间距按 `screen.shape[1] / reference_size[0]` 缩放，与 `scan_repeated_templates` 的方形抑制同一把尺子；OCR 失败按「读不出」处理不外抛。 |
| `games/epic7/knights_donation.py` | 接线到共享入口，删掉路线私有的 `_support_row_label`。`SUPPORT_ROW_LABEL` 由 `"支援1个"` 改成 `re.compile(r"支援\d+个")` —— `support_page_short_material` 实测读出「支援2个」「支援4个」，写死会把这两行判成身份未确认而漏支援。阈值 0.55 与行为不变。 |
| `games/epic7/evidence/sanctuary.py` | 新增 `CLAIM_ROW_LABEL="领取奖励"`、`CLAIM_CANDIDATE_PROBE=0.70`；`claimable_rows` 加身份判据，`unconfirmed` 非空即抛 `InvalidVisualMeasurement`。旧口径认不到就当「这页没得领」提前收工，漏领且无人知晓。 |
| `games/epic7/evidence/pet_adoption.py` | 新增 `COOLDOWN_ROW_LABEL="后可购买"`、`COOLDOWN_CANDIDATE_PROBE=0.75`；`cooldown_rows` 同上。旧口径少认一行，那一行会被当成「可买」而去点（白点）。 |
| `tests/test_repeated_row_identity.py` | 新增 17 例：救回 / 拒绝 / 读不出 / 误读 / 正则与字面量两种 accept / `fullmatch` 而非 `search` / `passed` 不被改写也不重复 / 标签缓存只读一次 / 读不出缓存为空串 / 越界 None / OCR 异常不外抛 / 圣域与宠物 fail-closed / 两个候选门槛的噪声帧反例。 |
| `tools/check.py` | `TEST_KEYWORD_OVERRIDES` 登记 `games/epic7/shared_text.py`。不登记的话改它只会跑 `test_unicode_path_guard.py` 加一条警告（已用 `--plan` 实测），定向门禁静默失效。 |
| `docs/decisions/0009-universal-vision-contract.md` | 新增 2026-12-08 补记：`probe_threshold` 是候选召回门槛不是验收门槛；位置永远来自模板；调用方必须先确认页面；`unconfirmed` 不得当成「这行没控件」；与 `confirm_text_template(repeated=True)` 并存。 |
| `docs/maintenance/{knights_donation,sanctuary,pet_adoption}.md` | 各自写明身份判据、候选门槛的实测依据与余量。 |
| 历史研究边界 | 当时记录实机复核、门槛标定、骑士团噪声扫描、商品名证据与读字开销预算；不作为当前开发任务。 |
| 方案评审历史记录 | 状态改为 `evaluated`，新增第十节评估结论；更正两处事实错误（`repeated` 分支并非零调用；迷宫购买按钮没有「已售」文案）。 |

## 三、没做完的是什么

- [ ] **三条路线都没有实机复核。** 圣域与宠物冷却行由 fail-open 改成 fail-closed，这是**异常退出条件的改变**：需在真实页面上确认不会把正常页面误停。
- [ ] **圣域 0.70 / 宠物 0.75 来自离线夹具**（各 19 张全目录扫描），不是实机标定。宠物跨页余量只有 0.07（`purchase_modal` 0.681 对真行 0.919），弹窗淡入时最容易越界。
- [ ] **骑士团 0.55 没有做全目录噪声底扫描**，余量未知（圣域与宠物都做了）。
- [ ] **迷宫「少认一类就 `continue` ⇒ 静默漏买」的缺口仍然存在。** 按钮文字在售罄与可买行都是「购买」，无「已售」文案；模板框内 OCR 仅 0.548/0.553（低于 0.62），还有一行读不出任何字。要另找几何/配额证据。
- [ ] **宠物商品名的 `ShopScanUnconfirmed` 停机没有改善。** 灰态帧读不出字、亮态帧丢首字（「般饲料」「物玩具」），接身份判据净收益为负。
- [ ] **读字开销没有在真实路线上量过。** 单区域首次约 1.3 秒（像素比对 4.9 毫秒），只在候选行上读并按行 y 缓存。
- [ ] **`stash@{0}`（公共层原型）尚未 drop**，确认本分支内容无误后可删。
- [ ] **全量记录**：`tools/check.py --full` 在最终内容上 4324 passed / 74 skipped / 1357 subtests
  passed（1921.66 秒），ruff + mypy 通过。首轮全量曾因本交接单与提案的 `status` 写了非法值
  `evaluated` 而红过 `test_docs_index.py::test_handover_notes_carry_metadata`，改回 `in-progress`
  后复跑该文件与新增回归 35 例全绿，再在最终内容上重跑全量。**离线绿色只证明识别契约，
  不能替代实机闭环。**

## 四、下一个人第一步该干什么

实机跑骑士团捐赠与圣域收菜各一轮：

```
.venv\Scripts\python.exe -m auto_game_unified.main --game epic7 --mode knights_donation --live --confirm RUN --window-backend pc --max-cycles 1
.venv\Scripts\python.exe -m auto_game_unified.main --game epic7 --mode sanctuary --live --confirm RUN --window-backend pc --max-cycles 1
```

判读标准：骑士团支援页上「支援N个」的行都被点到，「本人」「已满」不被点，日志里没有
`骑士团支援行身份未确认`；圣域精灵之森能正常领完并继续到倒计时，**没有**出现
`圣域可领行身份未确认`。出现后者先看日志里报的坐标与分数，多半是门槛与实机渲染的余量不够。

## 五、坑（试过但没用的）

- **别把 `accept` 写成精确字符串。** 骑士团需求个数会变（实测「支援2个」「支援4个」），全等写法会把这些行判成身份未确认 —— 少救一行，正是这个机制要修的病。
- **别把 `probe_threshold` 当成可以顺手放宽的锚点阈值。** 它只决定「哪些位置值得读字」，不参与验收；调它之前先跑全目录噪声扫描，别凭感觉。
- **别以为迷宫按钮有「已售」文案。** 提案原文这么写，实测是错的：售罄与可买都写「购买」，区分靠 `button_white_pixels`（售罄 0 / 可买 835~844）与同行 `0/1` 配额。
- **别给宠物商品名接身份判据。** 灰态帧读不出字，亮态帧丢首字，扩 40 像素也救不回来；接上去只是把「认不出」换成「认不全就停」。
- **别忘了 `shared_text.py` 要在 `tools/check.py` 登记。** 名字里没有路线关键词，不登记时改它只跑 unicode 路径护栏加一条警告，定向门禁静默失效。
- **别用未缩放的 `min_gap` 去重。** 与 `scan_repeated_templates` 的方形抑制不是同一把尺子，会在缩放画面上重复报同一行。
