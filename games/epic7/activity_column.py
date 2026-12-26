"""活动页左列入口的双向扫描参数。

页面身份由 activity_page_shell 判定；入口位置不作为判页证据。
先扫描当前帧，未命中时按有限滑动预算搜索两个方向；画面稳定无位移可用于判断边界。
手势方向仅影响扫描顺序，不扩大点击授权；两个方向均未命中时停止。
物理回顶方向尚无独立实机验证，不将有限扫描宣称为无限列表的完整覆盖。
"""

from __future__ import annotations

# 左列行高标定参考 74~84 像素。
ACTIVITY_ROW_HEIGHT = 84

# 一次滑多少像素。
#
# 取「接近 5 行」而不是一整屏：**步长必须小于搜索带的高度**，否则某一行可能
# 正好从带子上沿滑过去、两次取帧都没罩住（这就是「漏行」）。
# 搜索带是 ``ACTIVITY_COLUMN_Y1 - ACTIVITY_COLUMN_Y0`` = 940px，步长 400 还有
# 一倍多的重叠，怎么滑都漏不掉。
ACTIVITY_SCROLL_STEP = 400

# 滚动起点位于左列活动名称文字区 x=90。
#
# ⚠️ 与竖屏信息流不同：这一列**没有**一条干净的白边可躲 —— 左列整条是橙/白底
# 加装饰（实测 x=15/30/60/90/120 的彩色占比都在 0.17~0.24，没有任何一列干净）。
# 所以这里的选择不是「躲到干净的地方」，而是「退化成点击时点到什么」：
# x=90 正落在**活动名那一行文字**上，点中的效果只是切换选中项 —— 无害且可恢复，
# 比点到右侧插图/横幅（那些才会打开别的东西）安全得多。
ACTIVITY_SCROLL_X = 90

# ---- 两个方向的手势 ----
#
# 「更多精彩活动」是列表**头部的元入口**（它排在所有具体活动之前），所以
# **回顶那一下**是主方向：手指往下拖 ⇒ 内容下移 ⇒ 露出上面的行。
ACTIVITY_SCROLL_START_Y = 448
ACTIVITY_SCROLL_END_Y = ACTIVITY_SCROLL_START_Y + ACTIVITY_SCROLL_STEP  # 848
#
# 反方向（往列表尾部扫）。到顶了还没有，才用这一对。
ACTIVITY_SCROLL_TAIL_START_Y = ACTIVITY_SCROLL_END_Y
ACTIVITY_SCROLL_TAIL_END_Y = ACTIVITY_SCROLL_TAIL_START_Y - ACTIVITY_SCROLL_STEP

# 每个方向最多滑几次。两个方向合计 ≤ 2 × 3 = 6 次，最坏 6 × 400 = 2400px，
# 够覆盖一整屏列表（10~12 行 ≈ 1000px）还有余量。
#
# ⚠️ 上限必须是「每个方向」而不是「总共」：写在总共那就会让第 2 个方向
# 分不到额度，等于还是单向扫描。
ACTIVITY_SCROLL_LIMIT_PER_DIRECTION = 3

# 滚动动作持续多久（和 ``FEED_TASK_SCROLL_MS`` 同一量级）。
ACTIVITY_SCROLL_MS = 400

# 左列区域。x 20~420 = 列表文字那一列；原图 y 128~1068 = 列表可见区
# （上面 0~128 是「‹ 活动」横幅，下面 1068 之后是屏幕边缘）。
ACTIVITY_COLUMN_X0 = 20
ACTIVITY_COLUMN_X1 = 420
ACTIVITY_COLUMN_Y0 = 128
ACTIVITY_COLUMN_Y1 = 1068
