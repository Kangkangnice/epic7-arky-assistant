# 主线局部识别证据

这两个未经缩放的连续 RGB 区域来自同一真实通关提示画面。历史源可从
Git 提交 `ab8913e19b27d0185f70644b2f7ce50b132112f6` 追溯，编码 SHA256
`50e43921d5a5bb8d072e9e8b284c5c7a12d8b3a3671cd13003a4c9c59b7f2ca2`。
源图实际游戏内容从纵向第49像素开始，右侧自第1919列起为窗口边界。
没有补齐缺失的列，没有缩放、修复或合成场景。

| 局部文件 | 实际源矩形 (x,y,w,h) | 原始 RGB SHA256 |
| --- | --- | --- |
| complete_overlap_roi.png | (650,147,700,700) | 9d298f0313c8ee431f6b2f17650a91e3df6e32ab28fbe2d63ec61889479e3219 |
| next_stage_overlap_roi.png | (1450,927,469,202) | d1df67cc50f4376099765d47479e2e58f9fbeeeadd1a04c56932458c7bc26f5c |

`test_story_resume.py::StoryResumePriorityTests::test_complete_wins_over_next_stage` 先以当前正式匹配器
及同一阈值验证局部两锚点，再将这两项真实局部测量作为受控识别结果，
让当前正式状态机在独立真实原图上验证接力、优先级、关闭动作及轮次。
真实局部图不是合法游戏整帧，不进入 Runtime 或整页判据。
