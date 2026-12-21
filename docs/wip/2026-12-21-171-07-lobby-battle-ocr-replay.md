---
route: 171-07 大厅导航
status: in-progress
owner: 小刘
started: 2026-12-21
next_step: 在 Windows 双端离线验证原图 OCR 证据，保留来源页和位置检查。
---

# #171 · 07 大厅「战斗」亮背景离线复核

**初始复测：已复现 OCR 漏读。下方 07 草稿已实现原图修复候选，尚未放行。**

基线为 07 草稿候选 `e72a3770`。Windows 定向 [50764161880](https://github.com/Kangkangnice/epic7-arky-assistant/actions/runs/50764161880) 11 项过；其中 4 项是人为注入的缺失或偏移故障，不是这一次的自然漏读。

## 同帧自然复现

2026-12-15 亮背景截图，仓库 65×32 原模板，低通 σ=2.0，1.0 倍：

| 区域 | 低通评分（线为 0.82） | 模板中心（原图） | OCR 最终结果 |
| --- | ---: | --- | --- |
| 旧窗口宽 332，含右侧历史边带 | 0.83935 | (1818,486) | 唯一「战斗」，0.661，OCR 中心 (1818,486) |
| 仅实际内容宽 270 | 0.83935 | (1818,486) | 仍读到「支线故事」「竞技场」，没有「战斗」 |
| 往左补足 62 真实列 | 0.83935 | (1818,486) | 同样没有「战斗」 |

使用 RapidOCR 1.2.3 默认模型、现有单线程短文字参数、2× RGB/BGR 原样输入、OpenCV 5.1、ONNX Runtime 1.32（Linux）。**这张帧的变化发生在文字读取，不是模板过线或模板中心。** 此处单独测试证据，不证明窗口身份、前景、点击及转场。

探索候选以视觉命中为中心，只取周围实际像素 `102×62`，不写死落点。1× 白色文字掩膜在 12/15 亮背景及 12/03 PC 活动角标样本分别识别到「战斗」0.666、0.666，快选菜单覆盖反例未识别到「战斗」。该口径没有覆盖另一张亮背景、暗背景、竞技场邻近角标叠层效果，**不得仅凭两张调参样本接入**，也不替代其他原样模板命中路径。下次在 Windows 固定原有 OCR 依赖重放，独立扩大正/反集，包括移动、高亮、同名干扰与弹窗；只有两端同帧完整进场证据一致才提议接入。

## 复跑命令

从仓库根目录运行下列只读片段。它不创建窗口，也不发送输入，不修改模板文件。诊断路径手工计算分数，点击资格仍由生产流程确认。

```python
from pathlib import Path
import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

root = Path.cwd()
tpl = cv2.imread(str(root / "games/epic7/templates/navigation/lobby_battle.png"))
ocr = RapidOCR(det_limit_type="max", det_model_path=None,
               intra_op_num_threads=1, inter_op_num_threads=1)
scenes = {
    "epic7_navigation": (
        "lobby_bright_illustration_live_20261215",
        "lobby_bright_20261212",
        "lobby_dark_portrait_live_20261121",
        "lobby_battle_event_badge_pc_live_20261203",
        "quick_menu_over_lobby",
    ),
    "epic7_labyrinth_stone": ("lobby_battle_badge_on_arena_live_20261019",),
}
for folder, names in scenes.items():
    for name in names:
        frame = cv2.imread(str(root / "tests/fixtures" / folder / (name + ".png")))
        assert frame is not None and frame.shape[:2] == (1132, 1982)
        for label, left, right in (("old", 1650, 1982), ("visible", 1650, 1920),
                                   ("left-expand", 1588, 1920)):
            top, bottom = 430, 650
            area = frame[top:bottom, left:right]
            response = cv2.matchTemplate(cv2.GaussianBlur(area, (0, 0), 2.0),
                                         cv2.GaussianBlur(tpl, (0, 0), 2.0),
                                         cv2.TM_CCOEFF_NORMED)
            _, score, _, (x, y) = cv2.minMaxLoc(response)
            cx, cy = left + x + tpl.shape[1] // 2, top + y + tpl.shape[0] // 2
            lines, _ = ocr(cv2.resize(area, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
                            use_cls=False)
            print(name, label, round(score, 6), (cx, cy - 52),
                  [(text, round(float(conf), 3),
                    tuple(np.rint(np.asarray(box).mean(axis=0) / 2 + (left, top - 52)).astype(int)))
                   for box, text, conf in (lines or ())])
            if label == "visible" and score >= 0.82:
                patch = frame[cy - 31:cy + 31, cx - 51:cx + 51]
                mask = cv2.cvtColor(cv2.inRange(patch, (200,)*3, (255,)*3), cv2.COLOR_GRAY2BGR)
                local, _ = ocr(mask, use_cls=False)
                print("candidate-mask-probe", [(text, round(float(conf), 3))
                                              for _, text, conf in (local or ())])
```


## 07 默认原图路径候选

默认导航先确认大厅来源页，点击后仍须确认到达战斗菜单。「战斗」入口保留三条识别路径，不能概括为全部需要 OCR：

1. 普通高分模板：先在宽 270 的可见原图区匹配，过原阈值即取得候选，不要求读取「战斗」或 EVENT。
2. 独立 EVENT 路径：普通模板未取得候选时，独立核对局部战斗模板及 EVENT 角标，保留原模板阈值和水平对齐限制。
3. 文字兜底：前两条路径均未取得候选时，在宽 270 的可见原图区取视觉候选并读取唯一同位置「战斗」，置信度不变，允许已有白字/原图 0.85× OCR 重读。仅文字或错位文字均不能取得候选。

默认导航暂保留业务参考点与发送边界的转换：验收的后端实际落点为原图 (1818,486)，不得再次扣除 52。旧档案和专用影子对照仍保留原实现，不等同于默认导航的验证。

实际 `navigate` 入口离线回放使用迷宫生产计划的第一跳：两端分别检查亮背景文字兜底、暗背景普通模板、活动角标 EVENT 路径；另有覆盖菜单和 OCR 错位反例。Linux 启用 RapidOCR 的精确候选回放 21 项通过。6 组首跳各发出一个模拟后端原图点 (1818,486)，确认到达战斗菜单；浮层和 OCR 错位反例不接受。旧导航在同一双端亮背景回放会请求带旧边带的局部窗口而被新门禁挡住；只关文字重读的对照在两个端均未找到候选，启用后均恢复为 (1818,486)，视觉分数约 0.839348。Windows 检查和独立审核另行确认，不表示实机或 07 放行。
