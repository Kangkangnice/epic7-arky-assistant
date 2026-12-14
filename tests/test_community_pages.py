"""社区 H5 页面判据的离线验收。

判据是**判出来的页 == 这一帧肉眼看到的那一页**，不是「能判出个名字」——
判错的后果直接落在业务上（会在错的页面上点下去）。

⚠️ 这组用例刻意包含**反向断言**：每个锚点在自己的帧上必须命中，
同时在**其它页的帧**上必须不命中。只验正向的话，「共享控件当判据」那种事故
（2026-10-05 竞技场入口）照样能全绿。
"""

from __future__ import annotations

from pathlib import Path
import unittest
import unittest.mock

import cv2
import numpy as np

from auto_game_unified.games.epic7 import community_pages as cp
from auto_game_unified.tests.fixture_images import png_fixtures_of_size


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_community"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "community"

# 夹具 -> 这一帧**肉眼看到**的是哪一页（含叠层：帧名说的是当前顶层）。
#
# ⚠️ **只收 1080x1920 的标准竖屏帧**（= ``core.portrait.PORTRAIT_CANVAS``，也就是
# ``adb screencap`` 出来的那一套坐标）。刻意**不收** ``tasks_fresh_live_20261006.png``：
# 它是 1103x1899 的**窗口客户区**截图（另一个采集通道、带雷电自己的边框），
# 与本判据的坐标系不同口径 —— 拿它对分数没有意义（memory：「比几何前先确认两样本同口径」）。
# 下面 ``test_all_page_fixtures_are_at_the_portrait_canvas`` 会把这条口径钉住。
PAGE_FRAMES = {
    "feed_list_live_20261006": "feed_home",
    "exchange_center_live_20261006": "exchange_empty",
    "exchange_after_redeem_live_20261006": "exchange_center",
    "tasks_one_browse_done_live_20261006": "tasks_page",
    "tasks_all_done_live_20261006": "tasks_page",
    "item_detail_live_20261006": "item_detail",
    "order_confirm_live_20261006": "order_confirm",
    "redeem_success_live_20261006": "redeem_done",
    "share_sheet_live_20261006": "share_sheet",
    "post_detail_live_20261006": "post_detail",
    "network_error_live_20261006": "network_error",
    # 2026-10-07 真机补的三张：
    # `feed_before_signin` 是**未签到**的信息流（「每日签到」图标彩色 + 右上红点），
    # `feed_after_signin` 是**签到之后**的同一页（那块变灰），
    # `signin_success` 是「签到成功！」弹窗。前两张喂 `feed_signin_state` 的
    # 正负样本，第三张喂 `signin_done` 锚点。
    "feed_before_signin_live_20261007": "feed_home",
    "feed_after_signin_live_20261007": "feed_home",
    "signin_success_live_20261007": "signin_done",
    # 2026-10-08 真机补的一张：**帖子里的图片被点开放大成全屏**（图片查看器）。
    # 它是 10-08 两次实跑（18:58 / 19:10）卡死的那一屏，也是 10-07 20:39 那一屏。
    # ⚠️ 这一档的判据**不是模板**（见 ``cp.detect_image_viewer``）：上下两条全黑带
    # 占 0.8370、中间只有一张图 ⇒ 所有模板都匹配不上（实测最高分 0.0000），
    # 所以帧名认的是**结构**而不是锚点分数。
    "image_viewer_live_20261008": "image_viewer",
    # 2026-11-23 真机补的一张：**我的任务页·今日待签**（签到日历第 4 格有「领」角标）。
    # 它同时喂两件事：① 页面判据仍判 ``tasks_page``；② ``locate_tasks_signin_claim``
    # 的正向样本。已签状态的负样本用 ``tasks_all_done_live_20261006``（同一页、角标已消失）。
    "tasks_signin_todo_live_20261123": "tasks_page",
    # 2026-11-26 真机现场：社区首页已正常打开（可见每日签到红点与兑换入口），
    # 但底栏「首页」图标相对 10-06/10-07 的模板偏了 (1,2) 像素 ⇒ 固定窗口
    # 只拿到 0.5659（阈 0.82）⇒ 判 unknown ⇒ 走陌生页逃生按 ESC 退出社区。
    "feed_home_shifted_live_20261126": "feed_home",
    # 同一天实跑的第二处漂移：帖子详情的分享箭头偏 (1,2) 像素，固定窗口 0.5123 ⇒
    # unknown ⇒ 逃生按返回，浏览/分享两条任务反复作废。
    "post_detail_shifted_live_20261126": "post_detail",
    # 2026-12-13 晚间现场：同一「我的任务」页，行距从标定版 144px 压到 128px
    # （分享按钮中心 y1441，掉出标定行带），旧固定行带读成 unknown 后无进展超时。
    # 它喂 ① 页面判据仍判 tasks_page；② ``observe_task_rows`` 紧排版读数回归。
    "tasks_rows_tight_live_20261213": "tasks_page",
    # 2026-12-14 早上现场：浏览任务在信息流里把三周年配图的浅色底边当成正文点开，
    # 进图片查看器后 ESC 连按把社区退掉。喂官方帖「官」字标定位回归：这一帧上
    # 两张完整卡都带标（y772 / y1583），现找出来的落点必须是标中心。
    "feed_official_badges_live_20261214": "feed_home",
}


def fixture(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES / f"{name}.png"))
    if image is None:
        raise AssertionError(f"缺夹具 {name}")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


class CommunityPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.templates = cp.build_page_templates(TEMPLATES)

    # ---- 模板与区域 ----

    def test_every_anchor_has_a_template(self):
        """每一批锚点（页面判据 / 任务按钮 / 卡片 👍 / 兑换图标 / 签到「领」角标）
        都要有模板。

        ⚠️ 卡片 👍 也算在里面：它是**判据型**模板（「这一颗还没点过」就是靠它成立的），
        少了它 ``locate_card_like`` 会抛 ``KeyError`` —— 而那是泄漏到主循环里的
        崩溃，不是「没命中」。所以加载器必须 fail-closed 地把它一起读进来。
        """
        expected = sorted(
            a.name
            for a in (
                *cp.ANCHORS,
                *cp.TASK_BUTTON_ANCHORS,
                *cp.TASK_TITLE_ANCHORS,
                *cp.CARD_LIKE_ANCHORS,
                *cp.FEED_ICON_ANCHORS,
                *cp.FEED_BADGE_ANCHORS,
                *cp.SIGNIN_CLAIM_ANCHORS,
            )
        )
        self.assertEqual(sorted(self.templates), expected)
        self.assertIn("card_like_off", self.templates)
        self.assertIn("feed_icon_exchange", self.templates)
        self.assertIn("feed_official_badge", self.templates)
        self.assertIn("tasks_signin_claim", self.templates)

    def test_missing_page_template_fails_closed(self):
        """缺一张判据模板必须当场炸，不许「没有就当它没命中」式静默降级。"""
        with self.assertRaises(FileNotFoundError) as ctx:
            cp.build_page_templates(ROOT / "tests" / "fixtures" / "_no_such_templates")
        message = str(ctx.exception)
        self.assertIn("缺社区页面判据模板", message)
        # 报错要点名是哪一张，否则真机上只能靠猜
        self.assertIn("exchange_center", message)

    def test_signin_claim_badge_finds_only_the_today_cell(self):
        """「领」角标只在今日可领那一格上命中；签到完成后同一页不再命中。

        分离度（全库 22 张竖屏夹具 + 现场帧）：正向 **1.0000**、
        反向最高 **0.4768**（``feed_cards_all_todo``）、签到后同一页 **0.3865**。
        """
        today = cp.locate_tasks_signin_claim(
            fixture("tasks_signin_todo_live_20261123"), self.templates
        )
        badge_x, badge_y = 494, 795
        dx, dy = cp.SIGNIN_CLAIM_CELL_OFFSET
        self.assertEqual(today, (badge_x + dx, badge_y + dy))
        # 已签的同一页：角标消失 ⇒ 必须返回 None（调用方据此判「今天已经签过」）
        self.assertIsNone(
            cp.locate_tasks_signin_claim(
                fixture("tasks_all_done_live_20261006"), self.templates
            )
        )
        # 别的页面也不许命中（信息流 / 兑换中心）
        self.assertIsNone(
            cp.locate_tasks_signin_claim(
                fixture("feed_before_signin_live_20261007"), self.templates
            )
        )
        self.assertIsNone(
            cp.locate_tasks_signin_claim(
                fixture("exchange_before_redeem_live_20261007"), self.templates
            )
        )

    def test_anchor_regions_must_stay_inside_the_canvas(self):
        bad = cp.PageAnchor("bogus", (1000, 1900, 200, 200), "越界")
        with unittest.mock.patch.object(cp, "ANCHORS", (*cp.ANCHORS, bad)):
            with self.assertRaises(ValueError) as ctx:
                cp.assert_anchor_regions_inside_canvas()
        self.assertIn("bogus", str(ctx.exception))

    def test_landscape_frame_is_rejected(self):
        """横屏帧喂进来必须报错，不许判出个名字。"""
        with self.assertRaises(ValueError):
            cp.observe_pages(np.zeros((1080, 1920, 3), np.uint8), self.templates)

    def test_region_is_read_from_the_dataclass_not_hardcoded(self):
        """区域的**唯一来源**是 ``ANCHORS``；改区域只需改一处。"""
        for anchor in cp.ANCHORS:
            with self.subTest(anchor=anchor.name):
                self.assertIn(anchor.name, cp.PAGE_LABELS)

    # ---- 判页：正向 ----

    def test_judges_every_page_from_its_own_frame(self):
        for name, expected in PAGE_FRAMES.items():
            with self.subTest(frame=name):
                judgement = cp.judge_page(fixture(name), self.templates)
                self.assertEqual(judgement.name, expected, judgement.describe())

    def test_shifted_feed_home_uses_anchor_padding_not_a_lower_threshold(self):
        """2026-11-26 现场：首页图标偏了 (1,2) 像素，固定窗口只有 0.5659。

        ⚠️ 这条把修复形状钉死：**阈值不变、模板不变、只给这一颗锚点 4px 位移容差**。
        否则下一次有人靠把 ``THRESHOLD`` 调低或给所有锚点加 ``pad`` 凑过现场帧，
        帖子详情 / 网络提示 / 分享面板都会跟着冒牌过关。
        """
        self.assertEqual(cp.THRESHOLD, 0.82, "判据阈值被改了，现场帧是被降阈值凑过的")
        pads = {anchor.name: anchor.pad for anchor in cp.ANCHORS}
        # 只允许这三颗当天有现场证据的锚点带位移容差；其余必须保持老行为。
        padded = {"feed_home", "post_detail", "redeem_done"}
        for name, pad in pads.items():
            expected = 4 if name in padded else 0
            with self.subTest(anchor=name):
                self.assertEqual(pad, expected, f"{name} 的位移容差不是已取证范围")

        screen = fixture("feed_home_shifted_live_20261126")
        judgement = cp.judge_page(screen, self.templates)
        self.assertEqual(judgement.name, "feed_home", judgement.describe())
        self.assertGreater(judgement.confidence, 0.99)
        hit = [item for item in judgement.observations if item.name == "feed_home"]
        self.assertEqual(len(hit), 1)
        # 回读的是**真实命中位置**，不是名义区域；位移证据要能落到日志/测试里。
        self.assertEqual(hit[0].region, (126, 1740, 65, 100))

    def test_feed_home_padding_still_rejects_similar_and_loading_frames(self):
        """位移容差只解决 1~2px 漂移，不许把「像首页」的叠层/异常/加载页也放进来。

        反例取三类：帖子详情（底栏仍是青绿首页页签）、网络异常（H5 已死的整页提示）、
        加载中白屏。三者的业务后果完全不同：前者会拦下帖子任务，后两者会按首页去签到。
        """
        for name in (
            "post_detail_live_20261006",
            "network_error_live_20261006",
            "share_sheet_live_20261006",
        ):
            with self.subTest(frame=name):
                screen = fixture(name)
                judgement = cp.judge_page(screen, self.templates)
                self.assertNotEqual(judgement.name, "feed_home", judgement.describe())
                scores = cp.observe_pages(
                    screen, self.templates, names=("feed_home",), collect_all=True
                )
                self.assertEqual(len(scores), 1)
                self.assertLess(
                    scores[0].confidence,
                    cp.THRESHOLD,
                    f"{name} 上 feed_home 拿到 {scores[0].confidence:.4f}，位移容差放太宽",
                )

        loading = np.full((1920, 1080, 3), 255, np.uint8)
        judgement = cp.judge_page(loading, self.templates)
        self.assertEqual(judgement.name, "unknown", "加载中白屏不许被当成首页")
        scores = cp.observe_pages(
            loading, self.templates, names=("feed_home",), collect_all=True
        )
        self.assertEqual(len(scores), 1)
        self.assertLess(scores[0].confidence, cp.THRESHOLD)

    def test_shifted_post_detail_and_redeem_receipt_keep_their_boundary(self):
        """实跑暴露的另两处漂移：帖子详情与兑换成功回执。

        帖子详情现场帧在日志里只拿到 0.5123 ⇒ 浏览/分享反复作废；兑换成功回执只拿到
        0.6156 ⇒ 程序按返回当成没发生，随后重复点了「确认兑换」。两处都用 4px 位移
        容差修，不降阈值；同时钉住它们与订单确认/分享面板的边界。
        """
        post = cp.judge_page(
            fixture("post_detail_shifted_live_20261126"), self.templates
        )
        self.assertEqual(post.name, "post_detail", post.describe())
        self.assertGreater(post.confidence, 0.99)
        hit = [item for item in post.observations if item.name == "post_detail"]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0].region, (791, 1792, 110, 85))

        receipt = cp.judge_page(fixture("redeem_success_live_20261006"), self.templates)
        self.assertEqual(receipt.name, "redeem_done", receipt.describe())
        self.assertGreater(receipt.confidence, 0.99)

        for frame, anchor in (
            ("order_confirm_live_20261006", "redeem_done"),
            ("post_detail_shifted_live_20261126", "redeem_done"),
            ("redeem_success_live_20261006", "post_detail"),
            ("share_sheet_live_20261006", "redeem_done"),
        ):
            with self.subTest(frame=frame, anchor=anchor):
                scores = cp.observe_pages(
                    fixture(frame), self.templates, names=(anchor,), collect_all=True
                )
                self.assertEqual(len(scores), 1)
                self.assertLess(
                    scores[0].confidence,
                    cp.THRESHOLD,
                    f"{frame} 上 {anchor} 过阈，回执/页面边界被位移容差冲垮",
                )

    def test_every_page_has_at_least_one_frame(self):
        """每个锚点都得有真机帧验过，否则「已验证」是空话。"""
        covered = set(PAGE_FRAMES.values())
        for anchor in cp.ANCHORS:
            if anchor.name in cp.TASK_ROW_ANCHORS:
                continue
            if anchor.name in cp.STACK_ROOT_FALLBACKS:
                continue
            with self.subTest(anchor=anchor.name):
                self.assertIn(anchor.name, covered)

    # ---- 判页：反向（防「共享控件当判据」） ----

    def test_page_anchors_do_not_fire_across_stacks(self):
        """锚点不许**跨栈**命中。

        这条是事故防线：底部四格导航、左上角放大镜都曾是「看着像判据」的共享控件，
        逐像素相同地出现在好几页上。

        ⚠️ **同栈内**的下层锚点命中上层页面是正常的（弹窗是叠上去的、下层还在，
        见模块头那张叠层表）—— 例如兑换成功页上「确认兑换」按钮实测仍是 1.0000。
        所以这里只禁跨栈，栈内的顺序由 ``test_redeem_dialog_wins_over_the_page_beneath_it``
        那组用例管。
        """
        for frame_name, expected in PAGE_FRAMES.items():
            screen = fixture(frame_name)
            expected_stack = cp.PAGE_STACKS[expected]
            for anchor in cp.ANCHORS:
                if cp.PAGE_STACKS[anchor.name] in (expected_stack, "global"):
                    continue
                with self.subTest(frame=frame_name, anchor=anchor.name):
                    score = self._score(screen, anchor)
                    self.assertLess(
                        score, cp.THRESHOLD,
                        f"{frame_name}（{expected_stack} 栈）上 {anchor.name}"
                        f"（{cp.PAGE_STACKS[anchor.name]} 栈）拿到 {score:.4f} —— 跨栈命中",
                    )

    def test_every_page_anchor_has_a_stack(self):
        for anchor in cp.ANCHORS:
            with self.subTest(anchor=anchor.name):
                self.assertIn(anchor.name, cp.PAGE_STACKS)

    # ---- 任务行（三态：未完成 / 已完成 / 认不出） ----

    def test_reads_task_rows_on_every_known_layout(self):
        """两行任务在各排版下的读数都要与肉眼一致。

        ⚠️ **2026-10-11：清单里只剩 browse / share**（「点赞帖子」已摘掉，
        理由见 ``community_pages.TASK_ROWS`` 那段）。所以期望值里**不许再有 like** ——
        不是「它读不出来」，是它**已经不在清单里**、压根不会被读。
        """
        # (夹具, {行: 期望})
        cases = {
            "tasks_one_browse_done_live_20261006": {
                "browse": "todo", "share": "todo",
            },
            "tasks_all_done_live_20261006": {
                "browse": "done", "share": "done",
            },
        }
        for frame_name, expected in cases.items():
            screen = fixture(frame_name)
            rows = {row.key: row.state for row in cp.observe_task_rows(screen, self.templates)}
            with self.subTest(frame=frame_name):
                self.assertEqual(rows, expected)

    def test_task_rows_abstain_when_the_buttons_are_missing(self):
        """按钮位置是空白时每一行都必须认不出 —— 不许默认成「已完成」。"""
        blank = np.full((1920, 1080, 3), 255, np.uint8)
        rows = cp.observe_task_rows(blank, self.templates)
        self.assertEqual([row.state for row in rows], ["unknown"] * len(cp.TASK_ROWS))

    def test_task_rows_are_anchored_by_title_not_fixed_bands(self):
        """清单里每一行靠**标题文字**现找，按钮位置跟着标题推 —— 行距不写死。

        ⚠️ 2026-12-13 晚间现场：同一页面行距从标定版 144px 变成 128px，
        写死的分享行带 (900,1448,180,90) 只扫到 0.1603 ⇒ unknown ⇒ 等满 60 秒
        无进展超时退出。行位置必须现找，这里把「搜索带罩得住两版排版」钉住。

        断言名单仍然独立写死，不从 ``cp.TASK_ROWS`` 反推，
        否则「清单少了一行」这种改动它照样绿。
        """
        self.assertEqual([row.key for row in cp.TASK_ROWS], ["browse", "share"])
        for row in cp.TASK_ROWS:
            with self.subTest(row=row.key):
                self.assertIn(row.title_template, self.templates)
        x, y, w, h = cp.TASK_TITLE_STRIP
        # 两版排版里两行标题的实测文字带：
        # 144px 行距 y1174..1207 / y1462..1495；128px 行距 y1155..1188 / y1409..1442
        for top, bottom in ((1174, 1207), (1462, 1495), (1155, 1188), (1409, 1442)):
            with self.subTest(title_top=top):
                self.assertLessEqual(y, top)
                self.assertGreaterEqual(y + h, bottom)
        bx, bdy, bw, bh = cp.TASK_BUTTON_STRIP_OFFSET
        # 按钮搜索带：横向必须罩住标定按钮 x927..1049，纵向要容得下高 55 的按钮
        self.assertLessEqual(bx, 927)
        self.assertGreaterEqual(bx + bw, 1049)
        self.assertGreaterEqual(bh, 55)
        # 纵向偏移：按钮上沿＝标题上沿 +4 ⇒ 带顶必须在上沿之上、带底在下沿之下
        self.assertLessEqual(bdy, 4)
        self.assertGreaterEqual(bdy + bh, 4 + 55)

    def test_reads_task_rows_on_the_tight_row_spacing(self):
        """2026-12-13 晚间现场（行距 128px）：两行都必须读成 todo。

        这一帧就是超时退出的那张原图：分享按钮实际中心 y=1441，落在标定行带
        (1448..1538) 之外 ⇒ 旧实现读成 unknown（0.1603）。按标题现找后 ≥0.98。
        """
        screen = fixture("tasks_rows_tight_live_20261213")
        rows = {row.key: row for row in cp.observe_task_rows(screen, self.templates)}
        self.assertEqual(rows["browse"].state, "todo")
        self.assertEqual(rows["share"].state, "todo")
        self.assertEqual(rows["browse"].point, (989, 1186))
        self.assertEqual(rows["share"].point, (989, 1441))

    def _score(self, screen: np.ndarray, anchor: cp.PageAnchor) -> float:
        from auto_game_unified.core.matcher import best_match

        template = self.templates[anchor.name]
        x, y, w, h = anchor.region
        pad = anchor.pad
        patch = screen[y - pad : y + pad + h, x - pad : x + pad + w]
        score, _ = best_match(patch.astype(np.float32), template.astype(np.float32))
        return float(score)

    # ---- 叠层优先级 ----

    def test_redeem_dialog_wins_over_the_page_beneath_it(self):
        """成功弹窗盖在订单确认页上时，必须报「兑换成功」而不是「订单确认」。

        ⚠️ 这是叠层的核心：下层元素在上层被压暗后照样能拿高分
        （「确认兑换」按钮在成功弹窗页上实测仍是 1.0000），所以**光看分数会判错**，
        必须靠叠层次序。
        """
        screen = fixture("redeem_success_live_20261006")
        observations = cp.observe_pages(screen, self.templates)
        names = {o.name for o in observations}
        self.assertIn("redeem_done", names, "成功弹窗本身该命中")
        top = cp.top_page(observations)
        self.assertIsNotNone(top)
        self.assertEqual(top.name, "redeem_done")

    def test_layer_order_covers_every_page_anchor(self):
        for anchor in cp.ANCHORS:
            if anchor.name in cp.TASK_ROW_ANCHORS:
                continue  # 任务行判据不表达「在哪一页」，不进叠层表
            with self.subTest(anchor=anchor.name):
                self.assertIn(anchor.name, cp.LAYER_ORDER)

    def test_all_page_fixtures_are_at_the_portrait_canvas(self):
        """判页用的夹具必须是标准竖屏画布尺寸。

        ⚠️ 这条不是洁癖：不同采集通道（``adb screencap`` vs 窗口客户区截图）出来的帧
        **不是同一套坐标**（实测有 1103x1899 的），拿它对分数、量几何都没有意义。
        ``tasks_fresh_live_20261006.png`` 就是这样一个例外，它仍被读数测试引用，
        但**不参与判页**。
        """
        for name in PAGE_FRAMES:
            with self.subTest(frame=name):
                image = fixture(name)
                self.assertEqual(
                    (image.shape[1], image.shape[0]),
                    (cp.PORTRAIT_CANVAS[0], cp.PORTRAIT_CANVAS[1]),
                    f"{name} 不是标准竖屏画布，不能用来对判据分数",
                )

    def test_task_row_anchors_are_not_pages(self):
        """任务行判据不参与「当前在哪一页」——它表达的是「这一行做没做」。"""
        self.assertEqual(cp.top_page([cp.Observation("task_todo", 1.0, (0, 0, 1, 1))]), None)
        self.assertEqual(cp.top_page([cp.Observation("task_done", 1.0, (0, 0, 1, 1))]), None)

    # ---- 认不出就说不知道 ----

    def test_abstains_instead_of_guessing(self):
        """啥都不像的画面必须判 unknown —— 认错比认不出更糟。"""
        blank = np.full((1920, 1080, 3), 128, np.uint8)
        judgement = cp.judge_page(blank, self.templates)
        self.assertEqual(judgement.name, "unknown")
        self.assertEqual(judgement.observations, ())

    # ---- 栈根兜底 ----

    def test_stack_root_fallback_needs_the_root_anchor(self):
        """栈根兜底：栈根判据不在 ⇒ 不许兜底。"""
        self.assertIsNone(cp.resolve_stack_root([], "feed_home"))
        self.assertIsNone(cp.resolve_stack_root([], "item_detail"))

    def test_stack_root_fallback_is_blocked_by_overlays(self):
        """栈根判据在、但盖层也在 ⇒ 不许兜底（否则会把帖子详情判成首页列表）。"""
        root = cp.Observation("feed_home", 0.95, (125, 1738, 65, 100))
        self.assertIsNotNone(cp.resolve_stack_root([root], "feed_home"))
        blocked = cp.resolve_stack_root(
            [root, cp.Observation("post_detail", 0.99, (560, 1790, 440, 90))], "feed_home"
        )
        self.assertIsNone(blocked)

    def test_feed_frame_resolves_to_the_feed_stack_root(self):
        """首页列表帧上「没有正向判据」，但栈根兜底必须能认出来。"""
        observations = cp.observe_pages(fixture("feed_list_live_20261006"), self.templates)
        judgement = cp.resolve_stack_root(observations, "feed_home")
        self.assertIsNotNone(judgement)
        self.assertTrue(judgement.fallback)
        self.assertEqual(judgement.name, "feed_home")
        self.assertIn("兜底", judgement.describe())

    def test_post_detail_frame_does_not_resolve_to_the_feed_list(self):
        """帖子详情也带着「首页」青绿页签 —— 它判的是「在首页这个 Tab 栈里」，
        不是「在列表页」，所以盖层在时必须否掉兜底。"""
        observations = cp.observe_pages(fixture("post_detail_live_20261006"), self.templates)
        self.assertIn("post_detail", {o.name for o in observations})
        self.assertIsNone(cp.resolve_stack_root(observations, "feed_home"))

    def test_unknown_stack_root_is_a_programming_error(self):
        with self.assertRaises(KeyError):
            cp.resolve_stack_root([], "exchange_center")

    # ---- 图片查看器：结构性判据（**不是模板**）----

    def test_image_viewer_is_judged_from_its_own_frame(self):
        """把帖子里的图点开放大之后那一屏，必须判成 ``image_viewer``。

        ⚠️ 这一档**没有锚点、没有模板**：帧上上下两条全黑带占 0.8370，中间只有一张图，
        所有模板实测都拿 0.0000 ⇒ ``top_page`` 会返回 ``None``、整页判成 ``unknown``，
        而 ``unknown`` 在这条路线上等于「认不出画面」⇒ 主循环重试到超时、收尾还把
        已经打开的社区也关不掉。2026-10-08 两次实跑（18:58 / 19:10）都是这个形状。
        """
        judgement = cp.judge_page(fixture("image_viewer_live_20261008"), self.templates)
        self.assertEqual(judgement.name, "image_viewer", judgement.describe())
        self.assertIn("图片查看器", judgement.label)

    def test_image_viewer_never_fires_on_any_other_portrait_frame(self):
        """**全量负样本扫描**：``tests/fixtures`` 里除它自己以外的每一张竖屏帧都不许命中。

        只测正向抓不住「判据太松」——一条「黑行占比 ≥ 0.60」要是写松了，
        深色页面（帖子详情长图、兑换中心暗色卡）就可能被误判成查看器，
        后果是**在那个页面上按返回键**（把用户正常的页面退掉）。
        """
        scanned = 0
        for path in png_fixtures_of_size(FIXTURES.parent, cp.PORTRAIT_CANVAS):
            scanned += 1
            if path.stem == "image_viewer_live_20261008":
                continue
            with self.subTest(frame=path.stem):
                image = cv2.imread(str(path))
                self.assertIsNotNone(image, f"读不到反例夹具 {path.name}")
                self.assertIsNone(
                    cp.detect_image_viewer(image),
                    f"{path.stem} 被误判成图片查看器 —— 会在正常页面上按返回键",
                )
        # 别让「一张都没扫到」伪装成绿
        self.assertGreaterEqual(scanned, 15)

    def test_image_viewer_requires_a_content_band_not_touching_the_edges(self):
        """整屏纯黑（加载中的黑屏）不许当查看器 —— 那样会把正常页面按掉。"""
        self.assertIsNone(cp.detect_image_viewer(np.zeros((1920, 1080, 3), np.uint8)))
        # 黑带占 3/4，但内容带**贴着上边缘** ⇒ 不是查看器（查看器上下都有黑带）
        edge = np.zeros((1920, 1080, 3), np.uint8)
        edge[:480] = 200
        self.assertIsNone(cp.detect_image_viewer(edge))

    def test_image_viewer_rejects_a_landscape_frame(self):
        """横屏帧喂进来必须报错，不许「顺手」判成查看器。"""
        with self.assertRaises(ValueError):
            cp.detect_image_viewer(np.zeros((1080, 1920, 3), np.uint8))

    def test_image_viewer_centre_sits_inside_the_content_band(self):
        """兜底点击点必须落在内容带里。

        ⚠️ 这一档的动作本意是**按返回键**（``CommunityAction.press_back``），
        这个点只在返回键那一路没被认出来时兜底。但它不许落在黑带上 ——
        落在 ``(0, 0)`` 或黑边上是最难查的那种失败。
        """
        frame = cp.detect_image_viewer(fixture("image_viewer_live_20261008"))
        self.assertIsNotNone(frame)
        assert frame is not None
        top, bottom = frame.band
        self.assertLess(top, frame.center[1])
        self.assertGreater(bottom, frame.center[1])
        self.assertEqual(frame.center[0], cp.PORTRAIT_CANVAS[0] // 2)

    def test_image_viewer_is_flagged_as_a_global_overlay(self):
        """它盖在整屏上，层序必须在 ``network_error`` 之上（先收查看器再谈别的）。"""
        self.assertEqual(cp.PAGE_STACKS["image_viewer"], "global")
        self.assertIn("image_viewer", cp.STACK_OVERLAYS["feed_home"])
        self.assertLess(cp.LAYER_ORDER["image_viewer"], cp.LAYER_ORDER["network_error"])

    # ---- 信息流文字带（滚动证据）与官方帖「官」字标定位 ----

    def test_feed_text_band_accepts_body_text_and_rejects_a_photo(self):
        """三条判据的正负样本：正文通过；照片、空白、彩色块都不通过。

        ⚠️ 边界样本**按实测值构造**，不造极端值。造一坨纯色（``colorful=1.0``）看着更
        「像图片」，但那种样本**怎么放水都挡得住** —— 彩色上限调到 0.99 它照样红，
        护栏就成了摆设。这里按真机那张表来：正文带实测 ≤0.098、图片带 ≥0.147，
        ⇒ 0.15 与 0.09 一个该挡、一个该放，正好夹住 0.12 那道阈值。
        """
        white = np.full((12, 1080, 3), 255, np.uint8)
        # 白底 + 有字（3% 暗像素）
        text = white.copy()
        text[:, 40:400] = 0
        self.assertTrue(cp.feed_tap_band_is_text(text, 0, 12))
        # 纯白（卡片之间的白缝）
        self.assertFalse(cp.feed_tap_band_is_text(white, 0, 12))
        # 彩色照片：够暗但彩色占比高
        photo = np.full((12, 1080, 3), (40, 90, 200), np.uint8)
        self.assertFalse(cp.feed_tap_band_is_text(photo, 0, 12))
        # 黑白照片：彩色占比低、也够暗，但**不白** ⇒ 靠第 3 条挡掉
        gray_photo = np.full((12, 1080, 3), 128, np.uint8)
        self.assertFalse(cp.feed_tap_band_is_text(gray_photo, 0, 12))

        # --- 彩色那一条的**边界**：这是它唯一能单独拦下的形状 ---
        # 白底 + 有字 + 一小片彩色（15%）—— 典型的「白边插图 / 白底图」。
        # 白与暗两条都过得去，**只有彩色这一条能挡**。
        tinted = white.copy()
        tinted[:, :162] = (30, 60, 220)  # 162/1080 = 0.150 彩色
        tinted[:, 800:854] = 0  # 54/1080 = 0.050 暗（有字）
        band = tinted.reshape(-1, 3).astype(np.int16)
        colorful = float(((band.max(axis=1) - band.min(axis=1)) > cp.FEED_TAP_SATURATION).mean())
        self.assertAlmostEqual(colorful, 0.15, places=2)
        self.assertGreater(colorful, cp.FEED_TAP_COLORFUL_MAX)
        self.assertFalse(
            cp.feed_tap_band_is_text(tinted, 0, 12),
            "彩色占比 0.15 的白底图被判成文字带 —— 滚动证据会被图片噪声带偏",
        )
        # 同一形状、彩色降到 0.09（正文带实测上限）⇒ 必须放行，
        # 否则「阈值调得太紧、连正文都不认」这条反向毛病没人守。
        mostly_text = white.copy()
        mostly_text[:, :97] = (30, 60, 220)  # 0.090 彩色
        mostly_text[:, 800:854] = 0
        self.assertTrue(cp.feed_tap_band_is_text(mostly_text, 0, 12))

        # --- 真机那一条真实存在的「彩色过渡带」---
        # 现场帧 y 1714~1726：图片下沿 + 白缝 + 底栏图标顶，实测
        # colorful=0.147 / ink=0.048 / white=0.672 —— 白与暗**都过得去**，
        # 只靠彩色这一条挡住。宁可不要这一条模糊的带。
        live_gap = fixture("feed_list_live_20261006")[1714:1726]
        self.assertFalse(
            cp.feed_tap_band_is_text(live_gap, 0, 12),
            "真机那条贴边过渡带被判成正文 —— 宁可不要它，也不点上去",
        )

    def test_locate_feed_official_badge_returns_the_badge_center_on_live_feeds(self):
        """信息流各帧上现找出来的点必须是官方帖标题行首的「官」字标中心。"""
        expected = {
            "feed_list_live_20261006": (138, 1381),
            "feed_before_signin_live_20261007": (138, 1381),
            "feed_after_signin_live_20261007": (138, 1381),
            "feed_cards_all_todo_live_20261007": (138, 405),
            "feed_cards_mixed_live_20261007": (138, 1055),
            "feed_grid_at_top_live_20261009": (138, 1124),
            "feed_home_shifted_live_20261126": (139, 1381),
            "feed_official_badges_live_20261214": (139, 772),
        }
        for name, center in expected.items():
            with self.subTest(frame=name):
                self.assertEqual(
                    cp.locate_feed_official_badge(fixture(name), self.templates),
                    center,
                )

    def test_locate_feed_official_badge_abstains_outside_the_feed(self):
        """非信息流页上没有这张卡的外壳标 ⇒ 必须返回 None，调用方不蒙着点。

        ``signin_success`` / ``stranger_account_page`` 不列入：前者是盖在信息流上的
        弹窗、后者页面上仍保留信息流卡片，标物理可见，但它们不是 ``feed_home`` 判页，
        定位函数只在信息流状态里被调用。
        """
        for name in (
            "image_viewer_live_20261008",
            "post_detail_live_20261006",
            "post_detail_shifted_live_20261126",
            "tasks_rows_tight_live_20261213",
            "tasks_all_done_live_20261006",
            "tasks_one_browse_done_live_20261006",
            "exchange_center_live_20261006",
            "exchange_after_redeem_live_20261006",
            "share_sheet_live_20261006",
            "item_detail_live_20261006",
            "order_confirm_live_20261006",
            "redeem_success_live_20261006",
            "network_error_live_20261006",
        ):
            with self.subTest(frame=name):
                self.assertIsNone(
                    cp.locate_feed_official_badge(fixture(name), self.templates), name
                )

    def test_locate_feed_official_badge_rejects_a_landscape_frame(self):
        with self.assertRaises(ValueError):
            cp.locate_feed_official_badge(
                np.zeros((1080, 1920, 3), np.uint8), self.templates
            )


class FeedOfficialBadgeTests(unittest.TestCase):
    """浏览帖子的点击判据 = 官方帖标题行首的「官」字标（固定外壳图标）。

    ## 它守的是什么

    标是蓝底白字的圆角方块，与标题内容无关；命中即「这是一张官方帖子卡」。
    它把「点击落点」从像素统计（白底 / 有字 / 低彩色 / 通栏跨度）换成了对固定
    外壳图标的直接识别 —— 2026-12-14 早上现场的误点正是统计判据把三周年配图的
    浅色底边当成正文造成的。

    ## 尺子怎么立的

    正样本（8 帧 11 处官方标）全部 ≥0.98，非信息流页最高 ≤0.52；门槛 0.82
    必须离两边都有大余量，不能贴边。
    """

    FEED_FRAMES = (
        "feed_list_live_20261006",
        "feed_before_signin_live_20261007",
        "feed_after_signin_live_20261007",
        "feed_cards_all_todo_live_20261007",
        "feed_cards_mixed_live_20261007",
        "feed_grid_at_top_live_20261009",
        "feed_home_shifted_live_20261126",
        "feed_official_badges_live_20261214",
    )
    OTHER_FRAMES = (
        "image_viewer_live_20261008",
        "post_detail_live_20261006",
        "post_detail_shifted_live_20261126",
        "tasks_rows_tight_live_20261213",
        "exchange_center_live_20261006",
        "share_sheet_live_20261006",
    )

    @classmethod
    def setUpClass(cls):
        cls.templates = cp.build_page_templates(TEMPLATES)
        cls.badge = cls.templates["feed_official_badge"]

    def _score(self, screen: np.ndarray) -> float:
        x, y, w, h = cp.FEED_BADGE_STRIP
        score, _ = cp.best_match(
            screen[y : y + h, x : x + w].astype(np.float32),
            self.badge.astype(np.float32),
        )
        return float(score)

    def test_the_badge_threshold_sits_in_a_wide_gap_on_every_frame(self):
        positives = [self._score(fixture(name)) for name in self.FEED_FRAMES]
        negatives = [self._score(fixture(name)) for name in self.OTHER_FRAMES]
        self.assertGreaterEqual(min(positives), 0.95, positives)
        self.assertLessEqual(max(negatives), 0.60, negatives)
        self.assertGreaterEqual(cp.THRESHOLD - max(negatives), 0.15)
        self.assertGreaterEqual(min(positives) - cp.THRESHOLD, 0.15)

    def test_the_morning_misclick_frame_now_yields_the_official_badge(self):
        """12-14 早上的决策帧：落点必须是「官」字标中心，不是配图底边的旧误判点。

        这一帧上三周年活动配图底部有一条 12px 浅色带曾被旧统计判据选中，
        点击点 (400, 1240) 落在图里 ⇒ 打开图片查看器。现在现找出来的点是
        标题行首的「官」字标中心 (139, 772)。
        """
        screen = fixture("feed_official_badges_live_20261214")
        found = cp.locate_feed_official_badge(screen, self.templates)
        self.assertEqual(found, (139, 772))
        self.assertNotEqual(found, (400, 1240), "旧误判落点在配图上，绝不能再被选中")


if __name__ == "__main__":
    unittest.main()
