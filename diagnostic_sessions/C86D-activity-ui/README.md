# C86D 证据素材：活动页左列 UI 改版

来源：E7-20261230-2134-C86D.zip（0.1.8，build_id 35110d4a5b284a0990dfb7e934420078，2026-12-30 21:34）。

## 文件清单

| 文件 | 内容 | 来源与用途 |
|---|---|---|
| 01_live_full.jpg | 活动页整屏缩略（1440×810） | frames/01_20261230_213423_744765.png 等比缩放，便于快速看全貌 |
| 02_compare.jpg | 带标注对照图（1440×1620） | 现场左列滚动前后、现场行与旧模板并列，含分数标注 |
| 03_live_column_scroll_top.png | 左列滚动前局部（430×260） | frames/01 裁 (0,100)-(430,360)，原像素 |
| 04_live_column_scroll_mid.png | 第 6 次滑动前左列局部（430×260） | operations/0008 裁 (0,100)-(430,360)，原像素 |
| 05_live_row_original.png | 「更多精彩活动」行局部（260×60） | frames/01 裁 (0,235)-(260,295)，原像素 |
| 06_frame01_original.png | 整屏原像素 1920×1080 | frames/01_20261230_213423_744765.png，供重裁模板取源 |
| 07_operation0008_original.png | 整屏原像素 1920×1080 | operations/0008.png，第二位置真机帧，供正反例回放 |

旧模板文件不在本目录，直接使用仓库 `auto_game_unified/games/epic7/templates/navigation/` 下的同名素材：
`activity_more.png`、`activity_more_selected.png`、`activity_more_text_white.png`、`activity_web_entry.png`、`activity_page_shell_updated.png`。

## 已确认情况

游戏更新改版了活动页左列：「更多精彩活动」由灰色无箭头文字改为白色粗体带右箭头、无底色；列表顶部新增黑色折叠胶囊「网页活动入口」；旧版橙底白字的选中态在新 UI 中不再出现。左上角「‹ 活动」标题未变，外壳判据 `activity_page_shell_updated` 在帧 7–20 每帧 0.9680 / 0.90 命中。

0.1.8 的 `activity_more` 系列四张模板在全部 15 个观测帧均未命中：`activity_more` 最高 0.3462 / 0.82、`activity_more_selected` 最高 0.1976 / 0.82、`activity_more_text_white` 最高 0.3245 / 0.90、`activity_web_entry` 最高 0.5178 / 0.82。程序据此判定入口不在画面里，上下扫 9 屏后按 ESC 返回，识别到无效画面，抛 RuntimeError 退出码 1。21:18 已有一次同源失败。

## 当前做法与边界

- 最小改动：同名重裁 `activity_more.png` 为「› 更多精彩活动」紧裁整行（含箭头与文字，不带斜向插画背景）；搜索区 `[0,98,420,982]`、阈值 0.82、扫描与选中态护栏均不动。
- 不降阈值、不新增模板文件、不采用 OCR 单独点击（决策 0014 已否掉 OCR 读入口文字，0009 禁止 OCR 单独点击）。
- 选中态两张模板与 `modes.py` 导航步骤是否调整，取决于点击「› 更多精彩活动」后的实际画面，待实机确认。
