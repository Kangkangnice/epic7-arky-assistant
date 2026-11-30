---
route: 视觉迁移 P0 锚点台账
status: in-progress
owner: lead（接手上一位 agent 的半成品）
started: 2026-11-28
next_step: 需要离线盘点时再按固定样本运行；共享路线试用采用独立标注的真实页面回放。
---

# 交接单：P0 锚点台账（149 张覆盖图 + 26 个白名单锚点名）

> 进行中凭证，不是长期文档；P0 收口后删掉本文件，结论写回 `docs/VISION_ROLLOUT.md` §7。
> 2026-11-29 已用字节解码修复非 ASCII 路径并添加回归。下列全库量分步骤留作历史排查，
> 当前路线试用请看[集中验收交接](2026-11-29-shared-pc-acceptance.md)。

## 一、现在做到哪一步

- `tools/report_anchor_ledger.py` **已重写完成**（上一位 agent 的版本不可用，见第五节）。
- 登记点集合已经稳定：**166 个**（149 张 `templates/**/pc/**` 覆盖图逐个登记 + 17 个只在白名单里
  出现、没有覆盖图同名的锚点）。26 个白名单锚点名 100% 覆盖，无重复键。
- `tests/test_anchor_ledger.py` **13 条用例全绿**（21 s），只验登记点集合、分类顺序、并行拼装与冻结常量，
  不跑全库量分。
- **量分已从「一次铺三种表示」改成四轮按需**（见第二节），实测单价：
  单帧 1982x1132 跑完 166 个锚点，三种表示 = 9.36 s，只跑声明口径 = 3.59 s（省 62%）。
  905 帧 × 3.59 s ≈ 54 min 单核，16 worker 实测 **7.2 min**（本机 16 逻辑核、约 6 倍有效加速）。
  全流程（含 B/C 补量与 g）预计 **12~15 min/次**。
- 两次全库运行都因「跑太久」被叫停（第一次 47 min 未完成 = 旧设计；第二次是新设计，停在第一轮）。
  **`runtime_logs/anchor_ledger*.{csv,md,txt}` 仍未落盘**，只有 12 帧冒烟产物在
  `D:\AI\codex\auto_game\_tmp_ledger\`（未入库，可删）。
- 也就是说：**工具与登记点已完成，台账数据尚未产出**。P0 的完成标准（两次运行哈希一致、
  A/B/C/D/E/X 全部分类、抽检 20 条）**尚未满足**。
- 工作量下限是硬的：166 锚点 × 905 帧 × ~1.55 个版本 ≈ **23 万次模板匹配**，每次 ~12 ms。
  要再快只能缩帧池（会改冻结负例集的定义，属于口径变更，得先改 0009）。

## 二、已经改了什么

| 文件 | 改了什么 / 为什么 |
|---|---|
| `tools/report_anchor_ledger.py` | 整份重写。修正并行拼装错位、登记点重复、阈值缺失；把「正例/负例/量分/判类」口径写进 docstring；CSV 用 UTF-8-SIG（与 `runtime_logs/anchors_audit.csv` 一致），MD/TXT 用 UTF-8；量分改四轮按需（见下） |
| `tests/test_anchor_ledger.py` | 重写。13 条：pc 图逐张登记、白名单全覆盖、无重复键、`shared_of` 两种目录布局、平台判据只看路径标记、帧池排序、§3.3 六类顺序与「命中即停」、缺阈值不静默猜、阈值 ±0.02 敏感性、`_run` 分块拼回顺序、CSV 列与冻结常量 |

量分四轮（为什么要拆：一次性铺 822 个规格 × 905 帧要 47 min，拆完 12~15 min）：

1. **声明口径 × 两个版本 × 全部帧**（274 个规格）—— 正例集、E 类、A 类的 S+/S- 都只用它。
2. **白膜/低通只在该锚点自己的 PC 正例帧上补量** —— B 类的 S+ 只需要这几帧，不铺全库。
3. **A 类候选**只补一个「前两名分差 g」。
4. **B 类候选**先只量 S+ 更高的那个表示做全库 S-，没过的才补量另一个；**C 类候选**再扫 13 档尺度
   并对最佳档做一次全库 S-。

关键口径（已经写进 docstring，改之前先读）：

- **正例帧**：某锚点在声明口径（`AtomEvidence.match_mode`）+ 声明阈值 T 下，**共享版与覆盖版任一**
  版本 ≥ T 的帧。用「两版本取最高」是为了让覆盖图更差的锚点能判成 E，而不是先掉进 X。
- **分类只看 PC**：`S+_pc` 是 P(a) 里 PC 帧上的最高分；没有 PC 正例就判 X。
  `S+_emu` 只作参照列，不参与判类。
- **S+_pc / S- / m / e 取判类所用的那个表示与尺度**，所以四列互相自洽（`m = S+_pc − T`、`e = T − S-`）。
- **第 6 条 X 是兜底**：§3.3 只有六类，A/B/C 全不满足时没有第七类，落 X 并在备注写清哪项门槛没够。
- **敏感性**是「固定已量到的分数、只改判据阈值」的决策敏感性，不是重跑一遍（重跑会连正例集一起变）。
- 冻结常量：`MARGIN_A=0.05`、`EXCLUSIVE_A=0.10`、`GAP_A=0.05`、`MARGIN_BC=0.03`、
  `EXCLUSIVE_BC=0.05`、`EXPIRED_E=0.02`、尺度 0.94~1.06 步长 0.01。

## 三、没做完的是什么

- [ ] **重跑全库量分**（上一次被中止），确认三份产物落盘（`anchor_ledger.csv` / `_summary.md` / `_negatives.txt`）。
- [ ] **修 `load_rgb` 的非 ASCII 路径**（见第五节第 5 条）。全库有 5 张中文名帧现在被
      `cv2.imread` 静默读失败，对它们所有锚点都是 −1 分；不影响 `S-`（取 max），但会让这 5 张帧
      永远不可能是正例。修法：`np.fromfile(path, np.uint8)` + `cv2.imdecode(..., IMREAD_COLOR)`。
- [ ] **连跑两次比对哈希**：
      `Get-FileHash auto_game_unified/runtime_logs/anchor_ledger.csv -Algorithm SHA256`，两次必须一致。
- [ ] **抽检 20 条**：用 `_verify_sample.py`（在 `D:\AI\codex\auto_game\_verify_sample.py`，未入库）
      按台账的种子重算 `S+` 与命中坐标，要求 20 条零差异。
- [ ] **写 summary 里的 X 缺失说明核对**：X 若全是「缺 PC 正例帧」，要在交接结论里说清
      是「页面没进过现有帧」还是「进了但没过阈」，不能笼统写「帧不足」。
- [ ] **更新 `docs/VISION_ROLLOUT.md` §7 台账**（P0 那一行）与 §8 例外登记，然后删本交接单。
- [ ] **性能**：单次全库量分实测 **>47 min 仍未跑完**（16 worker）；按单帧 20 s 估的 20 min 偏乐观，
      真正吃时间的是 C 类候选的全库负例复量。提速按性价比排序：① 第一轮只算声明口径，白膜/低通只在
      该锚点的 PC 正例上补量；② 只有真正进入 B 类候选的锚点才做全库负例；③ C 类负例复量先筛掉
      33 个全屏区域锚点；④ 5 张中文名帧修好后帧池仍是 905 张，不要靠丢帧提速。

## 四、下一个人第一步该干什么

```powershell
cd D:\AI\codex\auto_game
# 1) 先看上一次跑到哪：日志只有 stderr 的 WARN，stdout 被 Tee-Object 缓冲，正常
Get-Content _ledger_run1.log -Tail 20
# 2) 修 load_rgb 后，同一条命令连跑两次（每次 45 min 起，必须 run_in_background）
.venv\Scripts\python.exe -u -m auto_game_unified.tools.report_anchor_ledger --workers 16
.venv\Scripts\python.exe -m auto_game_unified.tools.report_anchor_ledger --workers 16
# 3) 比对
Get-FileHash auto_game_unified\runtime_logs\anchor_ledger.csv -Algorithm SHA256
Get-FileHash runtime_logs\anchor_ledger.csv -Algorithm SHA256
# 4) 抽检
.venv\Scripts\python.exe _verify_sample.py
```

## 五、坑（试过但没用的）

1. **上一版的 `_parallel` 是错的**：`result[spec].append(rows[spec_index][chunk_index])` 把「第几个块」
   当成了「块内第几帧」，结果每个块只留 1 条，帧数对不上，后面按帧索引取分数会错位甚至越界。
   重写后：`_match_chunk` 返回整块数组，按块序 `np.concatenate`，帧序与并行度无关。
2. **白名单不能按 basename 拼 `pc/`**：`reward_popup_close` 的共享图在 `sanctuary/popup_close.png`，
   但锚点挂在 `moonlight_theater` 画像下。上一版用 `moonlight_theater/pc/popup_close.png` 找不到覆盖图，
   于是同一条锚点登记了两次（一次带覆盖版、一次不带）。正确做法：覆盖版 = `共享图.parent/pc/名字`。
3. **`by_name` 只取第一个 atom 会张冠李戴**：`result_title` 在 `craft_equipment` 与 `world_boss` 都有，
   上一版把白名单的 `result_title` 挂到了 `craft_equipment`。现在的处置：覆盖图行已经覆盖同名锚点就不再单列，
   白名单只保证「26 个名字都出现在台账里」。
4. **`templates/pc/hero/*` 与 `templates/hero/pc/*` 是同一张图的两份副本**（SHA256 相同）。
   两种目录布局都是 `TemplateDir` 的合法解析路径，所以**保留两行**并在备注写「双目录布局…字节相同」，
   不要当重复删掉——那样 149 张就对不上了。
5. **`cv2.imread` 读不了中文路径**（Windows ANSI）。`runtime_diagnostics/给user看的图/*.png`、
   `epic7_penguin_purchase/*成长祭坛.png` 这类会静默返回 None。必须走 `np.fromfile` + `cv2.imdecode`。
   ⚠️ 修完必须**两次都重跑**，否则哈希不可比。
6. **单次工具调用上限 600 s**。全库量分要 40 min 以上，只能 `run_in_background`，不要在前台等。
7. **PowerShell 控制台是 GBK**：`Get-Content` 看 UTF-8 中文 CSV 会显示成「璺嚎」这类乱码，文件本身没坏；
   要核对就用 Python 读。
8. **16 个 worker 时不要同时跑别的重活**：本机当时还有另一个 agent 在跑 Qt 界面测试，
   量分时间被拉长。

## 六、已知的产品风险（交接后要一起看）

- 905 帧里 PC 帧只有 123 张，覆盖不到 166 个登记点，预计 **X 类会很多**。这是「帧不足」不是「判据不行」，
  summary 里要逐条写清缺的是 PC 正例帧还是两类都没有。
- `story_star` 的 9 张图本来就只在 `pc/` 下（§1 例外：仅 PC 路线，不算覆盖图），它们会落 D 类，
  这是预期结论，不是漏判。
- 正例集由「声明阈值」定义，天生带一点循环：T 定得高低会改变 P(a)。所以台账里的 `m` 只能横向比较，
  不能当成「真实余量」的绝对值。
