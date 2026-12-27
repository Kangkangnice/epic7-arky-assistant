import os
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.core.image_io import imwrite
from auto_game_unified.core.matcher import (
    best_match,
    find_all_templates,
    find_best_template,
    find_template,
    load_template,
)


class TemplateMatchingTests(unittest.TestCase):
    def setUp(self):
        self.screen = np.zeros((80, 100, 3), dtype=np.uint8)
        self.template = np.array(
            [
                [[0, 0, 255], [0, 255, 0], [255, 0, 0]],
                [[255, 255, 0], [0, 255, 255], [255, 0, 255]],
            ],
            dtype=np.uint8,
        )
        self.screen[20:22, 40:43] = self.template

    def test_returns_global_center_and_score(self):
        match = find_template(self.screen, self.template, threshold=0.99)

        self.assertIsNotNone(match)
        self.assertEqual((41, 21), match.center)
        self.assertGreaterEqual(match.score, 0.99)

    def test_respects_search_region(self):
        match = find_template(
            self.screen,
            self.template,
            threshold=0.99,
            region=(0, 0, 30, 30),
        )

        self.assertIsNone(match)

    def test_best_match_keeps_score_below_business_threshold(self):
        rng = np.random.default_rng(7)
        template = rng.integers(0, 256, size=(10, 10, 3), dtype=np.uint8)
        changed = template.copy()
        changed[:3, :3] = 0
        screen = np.zeros((40, 40, 3), dtype=np.uint8)
        screen[12:22, 14:24] = changed

        best = find_best_template(screen, template, region=(0, 0, 40, 40))

        self.assertIsNotNone(best)
        self.assertLess(best.score, 0.999)
        self.assertIsNone(
            find_template(screen, template, 0.999, region=(0, 0, 40, 40))
        )


class MatchModeTests(unittest.TestCase):
    """``white_mask`` 口径：把「控件」从「背景」里抠出来再比。

    背景无关这件事**只能用分数证明** —— 同一枚图标贴在两种完全不同的底图上，
    原样比会掉下去、白掩膜比必须都站得住。下面的合成画面就是干这个的：
    一枚白十字画在中灰底上（模板的来源场景），再画到深色底上（换一条路线）。
    """

    #: 合成块边长；「图标」= 块里的一枚白色十字。
    SIZE = 20
    #: 两个场景的整体亮度，以及各自纹理的振幅。
    LIGHT = 150
    DARK = 40
    AMPLITUDE = 40

    def _scene(self, seed: int, background: int) -> np.ndarray:
        """有纹理的场景底图。

        ⚠️ 底图必须是**有结构的**，不能是纯色：``TM_CCOEFF_NORMED`` 减均值、
        除标准差 —— 纯色底换成另一个纯色底（150 → 40）分数**一点都不会掉**
        （实测 1.0000）。真实场景伤到判据的地方是底图的**纹理**，不是亮度。
        """
        rng = np.random.default_rng(seed)
        return rng.integers(
            max(0, background - self.AMPLITUDE),
            background + self.AMPLITUDE,
            (self.SIZE * 3, self.SIZE * 3, 3),
            dtype=np.uint8,
        )

    def _draw_cross(self, frame: np.ndarray, top: int, left: int) -> np.ndarray:
        frame[top + 4 : top + 16, left + 9 : left + 11] = 255
        frame[top + 9 : top + 11, left + 4 : left + 16] = 255
        return frame

    def _template(self) -> np.ndarray:
        """「生在中灰场景里的那张模板」：一块中灰纹理 + 白十字。"""
        start = self.SIZE
        block = self._scene(1, self.LIGHT)[
            start : start + self.SIZE, start : start + self.SIZE
        ].copy()
        return self._draw_cross(block, 0, 0)

    def test_the_same_icon_matches_on_a_completely_different_background(self):
        template = self._template()
        # 同一个场景（纹理逐像素一致）—— 原样比满分。
        same = self._draw_cross(self._scene(1, self.LIGHT), self.SIZE, self.SIZE)
        # 另一条路线的场景：图标画法一样，底图纹理完全不同。
        other = self._draw_cross(self._scene(2, self.DARK), self.SIZE, self.SIZE)

        raw_same = matcher.find_best_template(same, template, mode="raw").score
        raw_other = matcher.find_best_template(other, template, mode="raw").score
        masked_same = matcher.find_best_template(
            same, template, mode="white_mask"
        ).score
        masked_other = matcher.find_best_template(
            other, template, mode="white_mask"
        ).score

        # 原样比：底图的纹理一换，分数就掉 ——
        # 这正是「判据在别的场景里悄悄失效」的样子。
        # （量级也和真机对得上：月塔事故帧原样比 0.7492~0.7704。）
        self.assertGreater(raw_same, 0.99)
        self.assertLess(raw_other, 0.85)
        # 白掩膜比：两个场景都是满分，因为掩膜里只剩图标的形状。
        self.assertGreater(masked_same, 0.99)
        self.assertGreater(masked_other, 0.99)
        self.assertAlmostEqual(masked_same, masked_other, places=6)

    def test_the_mask_survives_a_light_grey_background_too(self):
        """⚠️ 白色下界是 200，不是「灰度 > 180」那种松口径。

        亮灰底（180~199）在松口径下会整片变成白色，掩膜糊成一整块 ⇒ 图标反而
        认不出来（实测 ``epic7_expedition/battle.png`` 的浅灰天空：180 只剩
        0.4085、200 有 0.8347）。这条用例把「底下那一片亮灰必须留在掩膜外」钉死。
        """
        light_grey = 190
        frame = self._draw_cross(self._scene(3, light_grey), self.SIZE, self.SIZE)

        mask = matcher.white_mask(frame)

        # 底图的亮灰不算白 ⇒ 掩膜里只有十字，占全帧很小一块。
        self.assertLess(float(np.mean(mask > 0)), 0.20)
        # 而同一帧里那块「亮灰的图标区」整体不该被算成白 —— 只有十字是白的。
        self.assertEqual(
            matcher.WHITE_PIXEL_THRESHOLD,
            200,
            "白色下界被改动了：换这个数必须重扫全库真阳性/真阴性，不是随手调",
        )

    def test_the_default_mode_is_still_the_original_ruler(self):
        template = self._template()
        other = self._draw_cross(self._scene(2, self.DARK), self.SIZE, self.SIZE)

        default = matcher.find_best_template(other, template)
        raw = matcher.find_best_template(other, template, mode="raw")
        masked = matcher.find_best_template(other, template, mode="white_mask")

        self.assertEqual("raw", matcher.MATCH_MODE_RAW)
        self.assertEqual(raw, default, "默认口径被动过：既有 2000+ 条调用方的行为会一起变")
        self.assertNotEqual(default, masked)

    def test_an_unknown_mode_raises_instead_of_falling_back(self):
        """写错口径必须**出声**：静默退回原样比的话，阈值还是新口径的数字，
        判据会变成永假 —— 属于「判据不许静默降级」那一类。"""
        screen = self._draw_cross(self._scene(1, self.LIGHT), self.SIZE, self.SIZE)
        template = self._template()

        for call in (
            lambda: matcher.find_best_template(screen, template, mode="白掩膜"),
            lambda: find_template(screen, template, 0.5, mode="white"),
            lambda: best_match(screen, template, mode=""),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_the_cache_never_serves_one_mode_an_answer_meant_for_another(self):
        """两种口径的答案不能互相串 —— 串了就是「分数看着合理、其实换了把尺子」。"""
        remember = matcher.MATCH_CACHE_ENABLED
        matcher.MATCH_CACHE_ENABLED = True
        matcher._MATCH_CACHE.clear()
        try:
            template = self._template()
            other = self._draw_cross(self._scene(2, self.DARK), self.SIZE, self.SIZE)

            with mock.patch.object(
                matcher.cv2, "matchTemplate", wraps=matcher.cv2.matchTemplate
            ) as spy:
                raw = matcher.find_best_template(other, template, mode="raw")
                masked = matcher.find_best_template(
                    other, template, mode="white_mask"
                )

            self.assertEqual(2, spy.call_count, "换口径却吃了另一个口径的缓存答案")
            self.assertNotEqual(raw.score, masked.score)
        finally:
            matcher.MATCH_CACHE_ENABLED = remember
            matcher._MATCH_CACHE.clear()

    def test_the_smooth_mode_rescues_a_button_the_other_client_drew_softly(self):
        """同一个按钮被另一个客户端「画得更柔」时，原样比会掉分、低通口径能救回来。

        造法：把模板那块图案先轻微柔化再贴回画面 —— 模拟 PC 与模拟器在抗锯齿上的
        差别（实测差异就集中在笔画那一圈薄边上）。
        """
        template = self._template()
        scene = self._scene(1, self.LIGHT)
        sharp = self._draw_cross(scene, self.SIZE, self.SIZE)

        height, width = template.shape[:2]
        soft_template = cv2.GaussianBlur(template, (0, 0), 0.6)
        scene2 = self._scene(1, self.LIGHT)
        center_y, center_x = scene2.shape[0] // 2, scene2.shape[1] // 2
        scene2[
            center_y - height // 2 : center_y - height // 2 + height,
            center_x - width // 2 : center_x - width // 2 + width,
        ] = soft_template
        # 让「柔化」这一处成为画面上唯一的差异来源
        scene2 = cv2.GaussianBlur(scene2, (0, 0), 0.35)

        raw = matcher.find_best_template(scene2, template, mode="raw")
        smooth = matcher.find_best_template(scene2, template, mode="smooth")

        self.assertIsNotNone(raw)
        self.assertIsNotNone(smooth)
        self.assertGreater(
            smooth.score,
            raw.score,
            "低通口径没能把「换了画法」的同一块 UI 救回来",
        )
        # 原样那一侧必须一个字节不变
        self.assertEqual(
            matcher.find_best_template(sharp, template, mode="raw"),
            matcher.find_best_template(sharp, template),
        )

    def test_the_smooth_mode_is_registered_so_the_guard_rails_see_it(self):
        """登记进 ``MATCH_MODES`` ⇒ 证据层会自动校验它，写错也会出声。"""
        self.assertIn(matcher.MATCH_MODE_SMOOTH, matcher.MATCH_MODES)
        self.assertEqual("smooth", matcher.MATCH_MODE_SMOOTH)

    def test_white_mask_is_a_single_channel_zero_or_255_image(self):
        image = np.array(
            [
                [[255, 255, 255], [200, 199, 200]],
                [[0, 0, 0], [255, 255, 254]],
            ],
            dtype=np.uint8,
        )

        mask = matcher.white_mask(image)

        # 三通道**都**要过界：[200, 199, 200] 里 199 不够白 ⇒ 出局。
        np.testing.assert_array_equal(
            np.array([[255, 0], [0, 255]], dtype=np.uint8), mask
        )
        self.assertEqual(2, mask.ndim)
        # 单通道输入（调用方自己先裁好的掩膜）也要能收。
        np.testing.assert_array_equal(mask, matcher.white_mask(mask))

    def test_white_mask_uses_the_native_range_on_a_strided_rgb_region(self):
        source = np.array([[[201, 200, 255], [0, 0, 0], [255, 199, 255]]], dtype=np.uint8)
        region = source[:, ::2]
        with mock.patch.object(matcher.cv2, "inRange", wraps=matcher.cv2.inRange) as native:
            result = matcher.white_mask(region)
        np.testing.assert_array_equal(result, [[255, 0]])
        native.assert_called_once()

    def test_white_mask_accepts_opencv_mat_with_default_channel_metadata(self):
        image = cv2.Mat(np.array([[[201, 200, 255], [255, 199, 255]]], dtype=np.uint8))
        np.testing.assert_array_equal(matcher.white_mask(image), [[255, 0]])


class FindAllTemplatesTests(unittest.TestCase):
    """``find_all_templates``：同一个模板在一屏里出现多次时，**全部**都要拿到。

    实际用途就是骑士团捐赠的支援列表 —— 每一行右侧都有一个一模一样的绿色「支援1个」，
    而业务要逐个点过去；``find_best_template`` 永远只给最高分那一个，会死磕同一行。
    """

    #: 四个矩形的**左上角**（彼此相距 120 以上，远大于下面用的 min_gap）。
    CORNERS = ((20, 30), (140, 30), (260, 30), (20, 200))

    def _four_instances(self) -> tuple[np.ndarray, np.ndarray, set[tuple[int, int]]]:
        rng = np.random.default_rng(11)
        template = rng.integers(0, 256, size=(20, 20, 3), dtype=np.uint8)
        screen = np.zeros((300, 340, 3), dtype=np.uint8)
        for x, y in self.CORNERS:
            screen[y : y + 20, x : x + 20] = template
        return screen, template, {(x + 10, y + 10) for x, y in self.CORNERS}

    def test_returns_every_instance_instead_of_only_the_best(self):
        screen, template, expected = self._four_instances()

        found = find_all_templates(screen, template, 0.95, min_gap=40)

        self.assertEqual(4, len(found))
        self.assertEqual(expected, {match.center for match in found})
        # 分数降序 —— 调用方按「先点最有把握那个」的顺序取。
        self.assertEqual(
            sorted((match.score for match in found), reverse=True),
            [match.score for match in found],
        )

    def test_the_same_instance_is_not_reported_twice(self):
        """非极大值抑制半径之内只留一个峰（否则同一个按钮会被沿边缘报两次）。"""
        screen, template, _ = self._four_instances()

        tight = find_all_templates(screen, template, 0.95, min_gap=40)
        loose = find_all_templates(screen, template, 0.95, min_gap=400)

        self.assertEqual(4, len(tight))
        self.assertEqual(1, len(loose))

    def test_threshold_and_region_both_apply(self):
        screen, template, _ = self._four_instances()

        self.assertEqual([], find_all_templates(screen, template, 1.01, min_gap=40))
        in_region = find_all_templates(
            screen, template, 0.95, region=(130, 0, 60, 80), min_gap=40
        )

        self.assertEqual([(150, 40)], [match.center for match in in_region])

    def test_scaled_screen_keeps_the_aspect_ratio_contract(self):
        """``reference_size`` 与画面不一致时按比例缩放；宽高比不符就抛错。"""
        screen, template, expected = self._four_instances()
        scaled = cv2.resize(screen, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)

        found = find_all_templates(
            scaled, template, 0.90, reference_size=(340, 300), min_gap=40
        )

        self.assertEqual(
            {(x // 2, y // 2) for x, y in expected},
            {match.center for match in found},
        )

        with self.assertRaises(RuntimeError):
            find_all_templates(
                scaled, template, 0.90, reference_size=(340, 200), min_gap=40
            )


class TemplateLoadingTests(unittest.TestCase):
    """load_template 会缓存解码结果，缓存不能改变「读到的内容」。"""

    def test_matches_a_direct_decode_on_every_call(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.png")
            imwrite(path, np.array([[[0, 0, 255], [0, 255, 0]]], dtype=np.uint8))

            for _ in range(3):
                expected = cv2.cvtColor(
                    cv2.imread(path, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB
                )
                np.testing.assert_array_equal(expected, load_template(path))

    def test_recognition_trace_preserves_actual_loaded_template_identity(self):
        from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot
        with tempfile.TemporaryDirectory() as folder:
            first = os.path.join(folder, "first.png")
            second = os.path.join(folder, "second.png")
            pixels = np.arange(75, dtype=np.uint8).reshape(5, 5, 3)
            imwrite(first, pixels)
            imwrite(second, pixels[::-1].copy())
            template_a = load_template(first)
            template_b = load_template(second)
            screen = np.zeros((40, 40, 3), dtype=np.uint8)
            screen[10:15, 10:15] = template_a
            with recognition_scope():
                matcher.best_match_with_fallback("same_anchor", screen, template_a, 0.8)
                matcher.best_match_with_fallback("same_anchor", screen, template_b, 0.8)
                matcher.best_match_with_fallback("unregistered", screen, template_a.copy(), 0.8)
                rows = recognition_snapshot()
            self.assertEqual(first, rows[0]["details"]["template"])
            self.assertEqual(second, rows[1]["details"]["template"])
            self.assertIsNone(rows[2]["details"]["template"])
            self.assertIs(load_template(first), template_a)

    def test_reloads_when_the_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.png")
            imwrite(path, np.full((2, 2, 3), 10, dtype=np.uint8))
            self.assertEqual((2, 2, 3), load_template(path).shape)

            imwrite(path, np.full((5, 5, 3), 200, dtype=np.uint8))
            np.testing.assert_array_equal(
                np.full((5, 5, 3), 200, dtype=np.uint8), load_template(path)
            )

    def test_missing_file_still_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                load_template(os.path.join(folder, "missing.png"))

    def test_reads_templates_under_a_non_ascii_path(self):
        """装有中文目录（如 D:\\游戏\\…）时 cv2.imread 返回 None，必须按字节解码。"""
        with tempfile.TemporaryDirectory() as folder:
            directory = os.path.join(folder, "游戏")
            os.makedirs(directory)
            path = os.path.join(directory, "模板.png")
            expected = np.full((4, 4, 3), 200, dtype=np.uint8)
            ok, encoded = cv2.imencode(".png", expected)
            self.assertTrue(ok)
            encoded.tofile(path)

            np.testing.assert_array_equal(expected, load_template(path))

    def test_non_ascii_path_skips_imread_to_avoid_warnings(self):
        """非 ASCII 路径直接按字节解码：先试 imread 会为每张模板打一行 OpenCV WARN。"""
        with tempfile.TemporaryDirectory() as folder:
            directory = os.path.join(folder, "游戏")
            os.makedirs(directory)
            path = os.path.join(directory, "模板.png")
            expected = np.full((4, 4, 3), 200, dtype=np.uint8)
            ok, encoded = cv2.imencode(".png", expected)
            self.assertTrue(ok)
            encoded.tofile(path)

            with mock.patch.object(matcher.cv2, "imread") as imread:
                np.testing.assert_array_equal(expected, load_template(path))
            imread.assert_not_called()


class MatchCacheTests(unittest.TestCase):
    """匹配结果缓存的护栏：它**只能**省时间，绝不能改变任何答案。

    这一层最容易出的错是**键取得不够** —— 少喂了形状、少喂了一块像素，缓存就会把上一次
    的答案发给这一次，而且看上去完全正常（分数是个合理数字、坐标也像样）。
    所以这里逐条钉住：重复查询不重算、改了画面或模板必须重算、关掉缓存答案一样。
    """

    def setUp(self):
        # 记下**conftest 给的值**，最后一条用例要拿它验接线。
        self._suite_value = matcher.MATCH_CACHE_ENABLED
        self._size = matcher.MATCH_CACHE_SIZE
        matcher.MATCH_CACHE_ENABLED = True
        matcher._MATCH_CACHE.clear()
        rng = np.random.default_rng(23)
        self.screen = rng.integers(0, 256, size=(60, 80, 3), dtype=np.uint8)
        self.template = self.screen[10:26, 20:44].copy()

    def tearDown(self):
        matcher.MATCH_CACHE_ENABLED = self._suite_value
        matcher.MATCH_CACHE_SIZE = self._size
        matcher._MATCH_CACHE.clear()

    def _spy_on_matcher(self):
        """数一数「真正落回匹配引擎」的次数。"""
        return mock.patch.object(
            matcher.cv2, "matchTemplate", wraps=matcher.cv2.matchTemplate
        )

    def test_a_repeated_query_is_answered_from_the_cache(self):
        with self._spy_on_matcher() as spy:
            first = find_best_template(self.screen, self.template)
            second = find_best_template(self.screen, self.template)

        self.assertEqual(first, second)
        # 第二次必须**没有**再落回匹配引擎 —— 否则这条缓存等于没接上。
        self.assertEqual(1, spy.call_count)

    def test_a_changed_screen_is_never_answered_from_the_cache(self):
        changed = self.screen.copy()
        changed[5, 5, 0] = int(changed[5, 5, 0]) ^ 255

        with self._spy_on_matcher() as spy:
            find_best_template(self.screen, self.template)
            got = find_best_template(changed, self.template)

        self.assertEqual(2, spy.call_count, "画面变了却还吃缓存 = 会返回过期答案")
        # 拿掉缓存重算一次，逐个字段比 —— 缓存的答案必须与它**完全**一致。
        matcher._MATCH_CACHE.clear()
        self.assertEqual(find_best_template(changed, self.template), got)

    def test_a_changed_template_is_never_answered_from_the_cache(self):
        other = self.template.copy()
        other[0, 0, 0] = int(other[0, 0, 0]) ^ 255

        with self._spy_on_matcher() as spy:
            find_best_template(self.screen, self.template)
            got = find_best_template(self.screen, other)

        self.assertEqual(2, spy.call_count, "模板变了却还吃缓存 = 会返回过期答案")
        matcher._MATCH_CACHE.clear()
        self.assertEqual(find_best_template(self.screen, other), got)

    def test_two_templates_on_one_screen_do_not_share_an_answer(self):
        other = self.screen[40:56, 4:28].copy()

        with self._spy_on_matcher() as spy:
            first = find_best_template(self.screen, self.template)
            second = find_best_template(self.screen, other)

        self.assertEqual(2, spy.call_count)
        self.assertNotEqual(first, second)

    def test_the_digest_carries_the_shape_not_just_the_bytes(self):
        """``2x3`` 与 ``3x2`` 的字节完全一样 —— 指纹必须把它们分开，否则会互相串答案。"""
        flat = np.arange(6, dtype=np.uint8)
        wide = flat.reshape(2, 3)
        tall = flat.reshape(3, 2)

        self.assertNotEqual(
            matcher._match_key(wide, self.template),
            matcher._match_key(tall, self.template),
        )

    def test_the_digest_hashes_pixels_without_serializing_an_array_to_bytes(self):
        class ArrayWithoutBytes(np.ndarray):
            def tobytes(self, *args, **kwargs):
                raise AssertionError("The key should hash the array buffer directly")

        for screen in (self.screen, self.screen[1:, ::2]):
            with self.subTest(contiguous=screen.flags.c_contiguous):
                expected = matcher._match_key(screen.copy(), self.template)
                view = screen.view(ArrayWithoutBytes)
                self.assertEqual(expected, matcher._match_key(view, self.template))

    def test_a_disabled_cache_still_answers_correctly(self):
        with self._spy_on_matcher() as spy:
            first = find_best_template(self.screen, self.template)
            matcher.MATCH_CACHE_ENABLED = False
            matcher._MATCH_CACHE.clear()
            second = find_best_template(self.screen, self.template)

        self.assertEqual(first, second)
        self.assertEqual(2, spy.call_count, "关掉之后就不该再走缓存")

    def test_the_cache_is_bounded(self):
        matcher.MATCH_CACHE_SIZE = 5

        for index in range(8):
            template = self.template.copy()
            template[0, 0, 0] = index
            best_match(self.screen, template)

        self.assertLessEqual(len(matcher._MATCH_CACHE), 5)

    def test_the_suite_really_turns_it_on(self):
        """conftest 必须真的打开它 —— 否则全量会**悄悄**慢回去，没有任何报错。"""
        if os.environ.get("EPIC7_MATCH_CACHE", "1") == "0":
            self.skipTest("本次按环境变量关掉了匹配缓存")
        self.assertTrue(
            self._suite_value,
            "tests/conftest.py 没有打开 matcher.MATCH_CACHE_ENABLED",
        )


class ScaleFallbackTests(unittest.TestCase):
    """``SCALE_FALLBACK_*`` 的护栏。

    为什么要有这一组：扫尺寸是「多试几个假设取最高分」，**一定会**把某些画面的
    分数往上抬；抬多了就是误点。所以名单必须逐字钉住、档位必须覆盖实测漂移。
    """

    def test_the_anchor_whitelist_is_pinned(self):
        """名单逐字钉住 —— 加一颗锚点进来必须先跑 ``tools/audit_scale_fallback``。"""
        self.assertEqual(
            matcher.SCALE_FALLBACK_ANCHORS,
            frozenset(
                {
                    "team_battle_start",
                    "prepare_title",
                    "card_hint",
                    "card_decide",
                    "battle_failed",
                    "conquer_title",
                    "season_tower_title",
                    "stamina_material",
                    "next_stage",
                    "battle_turn_bar",
                    "lobby_episode_menu",
                    "battle_clear",
                    "entry_card",
                    "reward_popup_close",
                    # 2026-11-06 21:42 真机：PC 上分集页被画大 3.5%，
                    # 原样 white_mask 0.7658（阈 0.80）⇒ 入场后转场永不成立。
                    "watch_button",
                    "result_title",
                    "team_select_title",
                    "worldboss_title",
                    "auto_off",
                    "lobby_story",
                }
            ),
        )

    def test_the_steps_cover_the_measured_drift(self):
        """档位必须覆盖实测漂移（×0.9685 = −3.15%），且步长不许粗于 1%。

        这条钉的是「扫了等于没扫」：范围不够时最坏那一档刚好落在两个候选之间，
        分数照样过不了阈，而日志会显示「已经扫过了」，比不扫更难查。
        """
        steps = matcher.SCALE_FALLBACK_STEPS
        self.assertNotIn(1.0, steps, "原尺寸由常规路径先比掉，名单里不该有 1.00")
        self.assertLessEqual(min(steps), 0.97, f"下界不够：{min(steps)}")
        self.assertGreaterEqual(max(steps), 1.03, f"上界不够：{max(steps)}")
        # 1.00 那一档由常规路径覆盖，所以相邻两档隔着 1.00 时间隔是 0.02 属正常；
        # 其余相邻档必须紧到 0.01，否则「最坏那一档刚好落在两个候选中间」。
        ordered = sorted(steps)
        for left, right in zip(ordered, ordered[1:]):  # noqa: B905
            spans_one = left < 1.0 < right
            limit = 0.0200001 if spans_one else 0.0100001
            self.assertLessEqual(
                right - left, limit, f"档位 {left}->{right} 太粗，会漏掉中间那档"
            )

    def test_an_anchor_off_the_whitelist_behaves_exactly_like_before(self):
        """不在任何名单里的锚点：``locate_with_fallback`` 必须与 ``find_template`` 等价。"""
        screen = self._screen()
        template = self._strip()
        plain = find_template(screen, template, 0.9)
        wrapped = matcher.locate_with_fallback(
            "某个没登记的锚点", screen, template, 0.9
        )
        self.assertEqual(plain, wrapped)

    def test_the_sweep_only_fires_on_a_miss(self):
        """原样口径已经过阈时，**不许**再扫尺寸（否则热路径白付 6 次匹配）。"""
        screen = self._screen()
        template = self._strip()
        with mock.patch.object(
            matcher, "find_best_template", wraps=matcher.find_best_template
        ) as spy:
            found = matcher.locate_with_fallback(
                "prepare_title", screen, template, 0.9
            )
        self.assertIsNotNone(found)
        self.assertEqual(spy.call_count, 1, "过阈了还在扫尺寸")

    def _screen(self) -> np.ndarray:
        screen = np.zeros((240, 320, 3), dtype=np.uint8)
        screen[40:90, 60:220] = (240, 240, 240)
        screen[52:78, 72:208] = (20, 20, 120)
        return screen

    def _strip(self) -> np.ndarray:
        return self._screen()[40:90, 60:220].copy()


class BackendIsolationTests(unittest.TestCase):
    def test_emulator_never_runs_pc_only_fallbacks(self):
        """模拟器实跑时，PC 专属的低通 / 扫尺寸兜底一次都不许跑。

        PC 移植的红线：模拟器原来判对 / 判错都要保持原样，不能因为
        「多试一种口径」把原本不过阈的帧抬过阈。
        """
        rng = np.random.default_rng(0)
        screen = rng.integers(0, 256, (80, 100, 3), dtype=np.uint8)
        template = rng.integers(0, 256, (12, 12, 3), dtype=np.uint8)
        try:
            with mock.patch.object(
                matcher, "find_best_template", wraps=matcher.find_best_template
            ) as spy:
                matcher.set_active_backend("emulator")
                matcher.best_match_with_fallback(
                    "arena_ready", screen, template, 0.99, region=(0, 0, 100, 80)
                )
                self.assertEqual(spy.call_count, 1, "模拟器不该跑 PC 兜底")
            with mock.patch.object(
                matcher, "find_best_template", wraps=matcher.find_best_template
            ) as spy:
                matcher.set_active_backend("pc")
                matcher.best_match_with_fallback(
                    "arena_ready", screen, template, 0.99, region=(0, 0, 100, 80)
                )
                self.assertGreater(spy.call_count, 1, "PC 下低通兜底应仍生效")
        finally:
            matcher.set_active_backend("pc")


if __name__ == "__main__":
    unittest.main()


def test_repeated_scan_retains_candidate_budget_evidence(monkeypatch):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot

    response = np.full((20, 20), -1.0, dtype=np.float32)
    response[2, 2], response[15, 15] = 0.99, 0.91
    monkeypatch.setattr(
        matcher, "_strict_scan_response", lambda *_: ((response, 0, 0, 3, 3), None)
    )
    screen = np.zeros((24, 24, 3), dtype=np.uint8)
    with recognition_scope():
        scan = matcher.scan_repeated_templates(
            screen, screen[:3, :3], 0.8, min_gap=3, max_matches=1
        )
        event, = recognition_snapshot()
    assert not scan.matches and scan.rejection == "candidate_budget"
    assert event["result"] == "rejected"
    details = event["details"]
    assert details["candidate_limit"] == 1
    assert details["count"] is None
    assert details["observed_count_at_least"] == 2
    assert abs(details["overflow_score"] - 0.91) < 1e-5


def test_original_roi_preserves_pixels_scores_and_coordinates():
    from auto_game_unified.core import frame_geometry

    rng = np.random.default_rng(171)
    width, height = frame_geometry.RENDER_SIZE
    screen = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    template = screen[21:51, 1860:1893].copy()
    regions = ((1800, 0, 120, 100), (1800, 0, 120, 86), (1860, 13, 40, 50))
    for box in regions:
        x, y, w, h = box
        crop = screen[y:y+h, x:x+w]
        for mode in (matcher.MATCH_MODE_RAW, matcher.MATCH_MODE_WHITE_MASK):
            actual = find_best_template(screen, template, box, (width, height), mode=mode)
            local = find_best_template(crop, template, (0, 0, w, h), (w, h), mode=mode)
            assert actual is not None and local is not None
            assert actual.center == (local.center[0]+x, local.center[1]+y)
            assert actual.score == local.score and actual.scale == local.scale
    assert find_best_template(screen, template, regions[0], (width, height)).center == (1876, 36)


def test_original_matcher_rejects_rescaled_viewport():
    screen = np.zeros((540, 960, 3), np.uint8)
    template = np.arange(27, dtype=np.uint8).reshape(3, 3, 3)
    assert find_best_template(screen, template, (0, 0, 100, 100), (1920, 1080)) is None
    scan = matcher.scan_unique_template(screen, template, 0.8, (0, 0, 100, 100), (1920, 1080))
    assert scan.rejection == "viewport_mismatch"


def test_full_frame_repeated_match_rejects_non_native_shape_before_scoring():
    template = np.random.default_rng(319).integers(0, 256, (20, 20, 3), dtype=np.uint8)
    for size, bad_shape in (((1920, 1080), (1071, 1904, 3)), ((1080, 1920), (1904, 1071, 3))):
        screen = np.zeros(bad_shape, dtype=np.uint8)
        with mock.patch.object(cv2, "matchTemplate", side_effect=AssertionError("invalid frame was scored")):
            assert find_all_templates(screen, template, 0.90, reference_size=size) == []
        # A genuine-size frame preserves physical coordinates without projection.
        raw = np.zeros((*size[::-1], 3), dtype=np.uint8)
        raw[30:50, 40:60] = template
        assert [m.center for m in find_all_templates(raw, template, 0.99,
                    reference_size=size, region=(20, 20, 80, 80))] == [(50, 40)]


def test_declared_full_game_images_require_original_rgb_before_scoring_or_cache():
    for size in ((1920, 1080), (1080, 1920)):
        for channels, dtype in (((), np.uint8), ((1,), np.uint8),
                                ((4,), np.uint8), ((3,), np.float32)):
            shape = (*size[::-1], *channels)
            frame = np.zeros(shape, dtype=dtype)
            template = np.arange(30 * 30 * (channels[0] if channels else 1)).astype(dtype).reshape(
                (30, 30, *channels)
            )
            region = (20, 20, 80, 80)
            with mock.patch.object(cv2, "matchTemplate", side_effect=AssertionError("invalid original scored")):
                assert find_best_template(frame, template, region, size) is None
                assert find_template(frame, template, 0.8, region, size) is None
                assert matcher.scan_unique_template(frame, template, 0.8, region, size).rejection == "invalid_image"
                assert matcher.scan_repeated_templates(
                    frame, template, 0.8, region=region, reference_size=size,
                ).rejection == "invalid_image"
                assert find_all_templates(frame, template, 0.8, region=region, reference_size=size) == []


def test_local_grayscale_measurement_still_uses_exact_local_pixels():
    frame = np.random.default_rng(101).integers(0, 256, (70, 80), dtype=np.uint8)
    template = frame[14:24, 26:42].copy()
    assert find_best_template(frame, template, (0, 0, 80, 70), (80, 70)).center == (34, 19)
    assert matcher.scan_unique_template(frame, template, 0.99, (0, 0, 80, 70), (80, 70)).best.center == (34, 19)


def test_invalid_original_cannot_be_resolved_by_optional_measurement_cache(monkeypatch):
    size = (1920, 1080)
    rgb_float = np.zeros((1080, 1920, 3), dtype=np.float32)
    template = np.arange(27, dtype=np.float32).reshape(3, 3, 3)

    def forbidden(*_args):
        raise AssertionError("malformed full frame reached an optional measurement resolver")

    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    source = matcher._SOURCE_MATCH_RESOLVER.set(forbidden)
    strict = matcher._STRICT_SCAN_RESOLVER.set(forbidden)
    try:
        assert find_best_template(rgb_float, template, (0, 0, 30, 30), size) is None
        assert matcher.scan_unique_template(
            rgb_float, template, 0.99, (0, 0, 30, 30), size,
        ).rejection == "invalid_image"
    finally:
        matcher._SOURCE_MATCH_RESOLVER.reset(source)
        matcher._STRICT_SCAN_RESOLVER.reset(strict)
