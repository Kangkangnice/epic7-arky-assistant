"""Verify exact keys, bounded retention, isolation and fail-closed replay checks."""
import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.replay_vision_cache import (
    ReplayVisionCache, StrictResultCache,
)


def test_match_exact_input_and_returned_map_isolation():
    cache = ReplayVisionCache(verify=False)
    image = np.arange(64, dtype=np.uint8).reshape(8, 8)
    template = image[:2, :2].copy()
    args = (image, template, cv2.TM_SQDIFF)
    expected = cv2.matchTemplate(*args)
    first = cache.match(cv2.matchTemplate, *args)
    first[:] = -1
    assert np.array_equal(cache.match(cv2.matchTemplate, *args), expected)
    image[0, 0] += 10
    assert np.array_equal(cache.match(cv2.matchTemplate, *args), cv2.matchTemplate(*args))
    assert cache.stats["match_hits"] == 1
    assert cache.stats["match_computations"] == 2


def test_match_large_maps_and_explicit_buffers_are_not_cached():
    cache = ReplayVisionCache(verify=False, budget_bytes=128)
    image = np.zeros((400, 400), dtype=np.uint8)
    template = np.zeros((2, 2), dtype=np.uint8)
    cache.match(cv2.matchTemplate, image, template, cv2.TM_SQDIFF)
    cache.match(cv2.matchTemplate, image, template, cv2.TM_SQDIFF, mask=template)
    assert not cache.entries
    assert cache.stats["match_bypassed_map"] == 1


def test_verification_rejects_changed_match():
    cache = ReplayVisionCache(verify=True)
    pixels = np.ones((4, 4), dtype=np.uint8)
    template = pixels[:2, :2].copy()
    cache.match(lambda *args: np.zeros((3, 3), dtype=np.float32), pixels, template, 0)
    with pytest.raises(AssertionError, match="diverged"):
        cache.match(lambda *args: np.ones((3, 3), dtype=np.float32), pixels, template, 0)


def test_ocr_keys_engine_options_pixels_and_returns_independent_results():
    cache = ReplayVisionCache(verify=False)
    first, second = object(), object()
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    calls = []

    def infer(engine, image, **options):
        calls.append((engine, options))
        return ([["text", 0.99]], [0.1])

    result = cache.ocr(infer, first, pixels, use_cls=False)
    result[0][0][0] = "changed"
    assert cache.ocr(infer, first, pixels, use_cls=False)[0][0][0] == "text"
    cache.ocr(infer, second, pixels, use_cls=False)
    cache.ocr(infer, first, pixels, use_cls=True)
    pixels[0, 0] = 1
    cache.ocr(infer, first, pixels, use_cls=False)
    assert len(calls) == 4
    assert cache.stats["ocr_hits"] == 1


def test_empty_ocr_and_mutated_inputs_never_memoized():
    cache = ReplayVisionCache(verify=False)
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    engine = object()
    assert cache.ocr(lambda *args: (None, None), engine, pixels) == (None, None)

    def changed(engine, image):
        image[:] = 1
        return ([["text", 0.99]], None)

    cache.ocr(changed, engine, pixels)
    assert not cache.entries


def test_ocr_verification_does_not_compare_inference_elapsed():
    cache = ReplayVisionCache(verify=True)
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    engine = object()
    cache.ocr(lambda *args: ([["text", 0.99]], [1]), engine, pixels)
    assert cache.ocr(lambda *args: ([["text", 0.99]], [2]), engine, pixels)[1] == [2]
    with pytest.raises(AssertionError, match="diverged"):
        cache.ocr(lambda *args: ([["wrong", 0.99]], [3]), engine, pixels)


def test_shared_payload_budget_is_enforced():
    cache = ReplayVisionCache(verify=False, budget_bytes=40)
    cache._put("one", "a", 25)
    cache._put("two", "b", 25)
    assert cache.retained_bytes == 25
    assert cache.peak_bytes == 25
    assert cache._get("one") is None


def test_strict_scan_reuses_only_exact_roi_and_contract():
    rng = np.random.default_rng(57)
    screen = rng.integers(0, 256, (60, 80, 3), dtype=np.uint8)
    template = screen[12:20, 15:23].copy()
    cache = StrictResultCache(verify=False)
    options = dict(region=(10, 10, 35, 30), reference_size=(80, 60))
    original = matcher.scan_unique_template
    expected = original(screen, template, 0.95, **options)
    assert expected.best is not None and expected.best.center == (19, 16)
    assert cache.scan(original, screen, template, 0.95, **options) == expected
    other = screen.copy()
    other[0, 0] ^= 1
    assert cache.scan(original, other, template.copy(), 0.95, **options) == expected
    assert cache.stats["strict_hits"] == 1
    other[12:20, 15:23] ^= 255
    assert cache.scan(original, other, template, 0.95, **options) == original(
        other, template, 0.95, **options)
    cache.scan(original, screen, template, 0.90, **options)
    cache.scan(original, screen, template, 0.95, **options,
               mode=matcher.MATCH_MODE_SMOOTH)
    cache.scan(original, screen, template, 0.95, **options, template_scale=1.02)
    assert cache.stats["strict_hits"] == 1
    assert cache.stats["strict_computations"] == 5


def test_strict_scan_preserves_ambiguity_and_rejects_divergence():
    rng = np.random.default_rng(19)
    screen = rng.integers(0, 256, (50, 60), dtype=np.uint8)
    template = screen[5:13, 5:13].copy()
    screen[30:38, 35:43] = template
    cache = StrictResultCache(verify=True)
    result = cache.scan(matcher.scan_unique_template, screen, template, 0.95)
    assert result.rejection == "multiple_peaks" and result.alternative is not None
    assert cache.scan(matcher.scan_unique_template, screen.copy(), template, 0.95) == result
    assert cache.stats["strict_verified"] == 1
    with pytest.raises(AssertionError, match="diverged"):
        cache.scan(lambda *a, **kw: matcher.CandidateScan(result.best),
                   screen, template, 0.95)


def test_strict_scan_invalid_inputs_and_scaled_canvas_bypass_retention():
    cache = StrictResultCache(verify=False, max_entries=1)
    screen = np.arange(100, dtype=np.uint8).reshape(10, 10)
    template = screen[:2, :2].copy()
    original = matcher.scan_unique_template
    cache.scan(original, screen, template, 0.9, reference_size=(20, 20))
    assert cache.stats["strict_bypassed"] == 1
    assert not cache.entries
    invalid = cache.scan(original, screen, np.zeros((2, 2), dtype=np.uint8), 0.9)
    assert invalid.rejection == "uninformative_template"
    assert not cache.entries
    cache.scan(original, screen, template, 0.9)
    cache.scan(original, screen, template, 0.8)
    assert len(cache.entries) == 1
    assert cache.stats["strict_evictions"] == 1


@pytest.mark.parametrize("mode", [matcher.MATCH_MODE_SMOOTH, matcher.MATCH_MODE_WHITE_MASK])
def test_prepare_exact_pixels_and_output_isolation(mode):
    rng = np.random.default_rng(71)
    pixels = rng.integers(0, 256, (18, 20, 3), dtype=np.uint8)
    cache = ReplayVisionCache(verify=False)
    expected = matcher._prepare(pixels, mode)
    result = cache.prepare(matcher._prepare, pixels, mode)
    assert np.array_equal(result, expected)
    result[:] = 0
    assert np.array_equal(cache.prepare(matcher._prepare, pixels.copy(), mode), expected)
    assert cache.stats["prepare_hits"] == 1
    pixels[4, 5] = 255 - pixels[4, 5]
    assert np.array_equal(cache.prepare(matcher._prepare, pixels, mode),
                          matcher._prepare(pixels, mode))
    assert cache.stats["prepare_computations"] == 2


def test_prepare_config_mode_and_budget_are_distinct(monkeypatch):
    pixels = np.arange(144, dtype=np.uint8).reshape(12, 12)
    cache = ReplayVisionCache(verify=False, budget_bytes=pixels.nbytes)
    cache.prepare(matcher._prepare, pixels, matcher.MATCH_MODE_SMOOTH)
    cache.prepare(matcher._prepare, pixels, matcher.MATCH_MODE_WHITE_MASK)
    assert cache.retained_bytes == pixels.nbytes
    assert cache.stats["prepare_hits"] == 0
    monkeypatch.setattr(matcher, "SMOOTH_SIGMA", 1.5)
    assert np.array_equal(cache.prepare(matcher._prepare, pixels, matcher.MATCH_MODE_SMOOTH),
                          matcher._prepare(pixels, matcher.MATCH_MODE_SMOOTH))
    assert cache.retained_bytes <= cache.budget_bytes


def test_prepare_bypasses_raw_large_noncontiguous_and_invalid_inputs():
    cache = ReplayVisionCache(verify=False)
    image = np.zeros((400, 400, 3), dtype=np.uint8)
    assert cache.prepare(matcher._prepare, image, matcher.MATCH_MODE_RAW) is image
    cache.prepare(matcher._prepare, image, matcher.MATCH_MODE_SMOOTH)
    cache.prepare(matcher._prepare, image[:10, :10], matcher.MATCH_MODE_SMOOTH)
    with pytest.raises(ValueError):
        cache.prepare(matcher._prepare, image, "invalid")
    assert cache.stats["prepare_bypassed"] == 4
    assert not cache.entries


def test_prepare_verification_reexecutes_and_rejects_divergence():
    cache = ReplayVisionCache(verify=True)
    image = np.zeros((10, 12), dtype=np.uint8)
    mode = matcher.MATCH_MODE_SMOOTH
    cache.prepare(matcher._prepare, image, mode)
    cache.prepare(matcher._prepare, image.copy(), mode)
    assert cache.stats["prepare_verified"] == 1
    with pytest.raises(AssertionError, match="diverged"):
        cache.prepare(lambda image, mode: np.ones_like(image), image, mode)


def test_early_best_reuses_exact_nonraw_observations(monkeypatch):
    rng = np.random.default_rng(92)
    source = rng.integers(0, 256, (40, 50, 3), dtype=np.uint8)
    search = source[:, :40]
    template = source[5:15, 6:16].copy()
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    monkeypatch.setattr(matcher, "_MATCH_CACHE", matcher.OrderedDict())
    cache = ReplayVisionCache(verify=False)
    mode = matcher.MATCH_MODE_SMOOTH
    expected = matcher.best_match(search, template, mode=mode)
    assert cache.best_before_prepare(matcher.best_match, search, template, mode=mode) == expected
    assert cache.best_before_prepare(matcher.best_match, search, template, mode=mode) == expected
    assert cache.stats["early_hits"] == 1
    search[0, 0] ^= 255
    assert cache.best_before_prepare(matcher.best_match, search, template, mode=mode) == (
        matcher.best_match(search, template, mode=mode))
    cache.best_before_prepare(matcher.best_match, search, template, mode=matcher.MATCH_MODE_WHITE_MASK)
    assert cache.stats["early_computations"] == 3


def test_early_best_verify_and_disabled_cache(monkeypatch):
    cache = ReplayVisionCache(verify=True)
    image = np.arange(100, dtype=np.uint8).reshape(10, 10)
    template = image[:3, :3].copy()
    mode = matcher.MATCH_MODE_SMOOTH
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    monkeypatch.setattr(matcher, "_MATCH_CACHE", matcher.OrderedDict())
    cache.best_before_prepare(matcher.best_match, image, template, mode=mode)
    cache.best_before_prepare(matcher.best_match, image, template, mode=mode)
    assert cache.stats["early_verified"] == 1
    with pytest.raises(AssertionError, match="diverged"):
        cache.best_before_prepare(lambda *a, **kw: (0.123, (99, 99)),
                                  image, template, mode=mode)
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", False)
    assert cache.best_before_prepare(matcher.best_match, image, template, mode=mode) == (
        matcher.best_match(image, template, mode=mode))
    assert cache.stats["early_bypassed"] == 1


@pytest.mark.parametrize("interpolation", [cv2.INTER_AREA, cv2.INTER_CUBIC])
def test_template_resize_exact_pixels_and_isolated_returns(interpolation):
    rng = np.random.default_rng(93)
    image = rng.integers(0, 256, (20, 30, 3), dtype=np.uint8)
    cache = ReplayVisionCache(verify=False)
    size = (23, 15)
    expected = cv2.resize(image, size, interpolation=interpolation)
    first = cache.resize_template(cv2.resize, image, size, interpolation=interpolation)
    first[:] = 0
    assert np.array_equal(cache.resize_template(cv2.resize, image.copy(), size,
                                               interpolation=interpolation), expected)
    assert cache.stats["resize_hits"] == 1
    image[5, 5] ^= 255
    assert np.array_equal(cache.resize_template(cv2.resize, image, size, interpolation=interpolation),
                          cv2.resize(image, size, interpolation=interpolation))
    assert cache.stats["resize_computations"] == 2


def test_template_resize_preserves_geometry_scales_and_scope(monkeypatch):
    rng = np.random.default_rng(94)
    screen = rng.integers(0, 256, (60, 80, 3), dtype=np.uint8)
    template = screen[12:25, 16:35].copy()
    region = (10, 8, 50, 45)
    scales = (0.97, 1.0, 1.05)
    expected = [matcher._template_search(screen, template, region, (80, 60), scale)
                for scale in scales]
    cache = ReplayVisionCache(verify=True)
    cache.install_resize(monkeypatch)
    for _ in range(2):
        for scale, before in zip(scales, expected, strict=True):
            after = matcher._template_search(screen, template, region, (80, 60), scale)
            assert before is not None and after is not None
            assert before[2:] == after[2:]
            assert np.array_equal(before[0], after[0])
            assert np.array_equal(before[1], after[1])
    assert cache.stats["resize_verified"] == 2
    cv2.resize(template, (15, 10), interpolation=cv2.INTER_AREA)
    assert cache.stats["resize_calls"] == 4


def test_template_resize_rejects_different_interpolation_and_output():
    image = np.arange(100, dtype=np.uint8).reshape(10, 10)
    cache = ReplayVisionCache(verify=True, budget_bytes=100)
    for method in (cv2.INTER_AREA, cv2.INTER_CUBIC):
        cache.resize_template(cv2.resize, image, (7, 7), interpolation=method)
    assert cache.stats["resize_hits"] == 0
    with pytest.raises(AssertionError, match="diverged"):
        cache.resize_template(lambda *a, **kw: np.zeros((7, 7), dtype=np.uint8),
                              image, (7, 7), interpolation=cv2.INTER_CUBIC)
    assert cache.retained_bytes <= cache.budget_bytes


def test_template_decode_content_and_return_isolation():
    image = np.arange(10 * 12 * 3, dtype=np.uint8).reshape(10, 12, 3)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    cache = ReplayVisionCache(verify=False)
    first = cache.decode_template(cv2.imdecode, encoded, cv2.IMREAD_COLOR)
    first[:] = 0
    assert np.array_equal(cache.decode_template(cv2.imdecode, encoded.copy(), cv2.IMREAD_COLOR),
                          image)
    assert cache.stats["decode_hits"] == 1
    other = image.copy()
    other[1, 2] = 255
    ok, changed = cv2.imencode(".png", other)
    assert ok
    assert np.array_equal(cache.decode_template(cv2.imdecode, changed, cv2.IMREAD_COLOR),
                          other)
    assert cache.stats["decode_computations"] == 2


def test_template_decode_preserves_actual_read_scope_and_missing_files(tmp_path, monkeypatch):
    from auto_game_unified.core import image_io

    path = tmp_path / "模板.png"
    image = np.arange(10 * 12 * 3, dtype=np.uint8).reshape(10, 12, 3)
    assert image_io.imwrite(path, image)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    cache = ReplayVisionCache(verify=True)
    cache.install_template_decode(monkeypatch)
    expected = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    assert np.array_equal(matcher.load_template(str(path)), expected)
    matcher._TEMPLATE_CACHE.clear()
    assert np.array_equal(matcher.load_template(str(path)), expected)
    assert cache.stats["decode_verified"] == 1
    # A direct decode outside load_template is never intercepted by this cache.
    assert np.array_equal(image_io.imread(path), image)
    assert cache.stats["decode_calls"] == 2
    path.unlink()
    matcher._TEMPLATE_CACHE.clear()
    with pytest.raises(FileNotFoundError):
        matcher.load_template(str(path))
    assert cache.stats["decode_calls"] == 2


def test_template_decode_unsupported_invalid_and_divergent_results():
    image = np.arange(100, dtype=np.uint8).reshape(10, 10)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    cache = ReplayVisionCache(verify=True)
    grey = cache.decode_template(cv2.imdecode, encoded, cv2.IMREAD_GRAYSCALE)
    assert np.array_equal(grey, image)
    assert cache.stats["decode_bypassed"] == 1
    invalid = np.arange(10, dtype=np.uint8)
    assert cache.decode_template(cv2.imdecode, invalid, cv2.IMREAD_COLOR) is None
    assert not cache.entries
    cache.decode_template(cv2.imdecode, encoded, cv2.IMREAD_COLOR)
    with pytest.raises(AssertionError, match="diverged"):
        cache.decode_template(lambda *a: np.zeros((10, 10, 3), dtype=np.uint8),
                              encoded, cv2.IMREAD_COLOR)


def test_paired_replay_schedule_and_verify_gate():
    from auto_game_unified.tools.measure_replay_vision import run_order, verification_ok

    modes = ("off", "strict-verify", "strict-reuse")
    assert run_order(modes, paired=False) == [(mode, mode) for mode in modes]
    assert run_order(modes, paired=True) == [
        ("strict-verify", "strict-verify"),
        ("off", "off"),
        ("strict-reuse", "strict-reuse"),
        ("strict-reuse-2", "strict-reuse"),
        ("off-2", "off"),
    ]
    assert not verification_ok([], "strict")
    assert not verification_ok([{"strict_hits": 0, "strict_verified": 0}], "strict")
    assert not verification_ok([{"strict_hits": 2, "strict_verified": 1}], "strict")
    assert verification_ok([{"strict_hits": 2, "strict_verified": 2}, {}], "strict")


def test_native_atom_cross_case_exact_results_and_roi_mutation(monkeypatch):
    from auto_game_unified.core import vision_session
    from auto_game_unified.tests.replay_vision_cache import NativeObservationCache

    rng = np.random.default_rng(105)
    screen = rng.integers(0, 256, (48, 64, 3), dtype=np.uint8)
    template = screen[8:17, 12:21].copy()
    anchor = vision_session.Anchor(template, (4, 4, 32, 32), 0.95, (64, 48))
    session = vision_session.VisionSession()
    original = vision_session.VisionSession.read_native_atom
    cache = NativeObservationCache(verify=True)
    cache.begin_case()
    cache.install(monkeypatch)
    expected = original(session, screen, anchor)
    assert session.read_native_atom(screen, anchor) == expected
    cache.begin_case()
    screen[47, 63] ^= 255
    assert session.read_native_atom(screen, anchor) == expected
    assert cache.stats["atom_cross_case_hits"] == 1
    assert cache.stats["atom_verified"] == 1
    screen[8, 12] ^= 255
    assert session.read_native_atom(screen, anchor) == original(session, screen, anchor)
    assert cache.stats["atom_misses"] == 2


def test_native_atom_policy_and_unknown_never_share(monkeypatch):
    from auto_game_unified.core import vision_session
    from auto_game_unified.tests.replay_vision_cache import NativeObservationCache

    rng = np.random.default_rng(106)
    screen = rng.integers(0, 256, (32, 40, 3), dtype=np.uint8)
    anchor = vision_session.Anchor(screen[4:12, 5:13].copy(), (0, 0, 40, 32),
                                   0.99, (40, 32))
    session = vision_session.VisionSession()
    cache = NativeObservationCache(verify=False)
    cache.begin_case()
    original = vision_session.VisionSession.read_native_atom
    for backend in ("pc", "emulator"):
        monkeypatch.setattr(matcher, "ACTIVE_BACKEND", backend)
        for fallback in (False, True):
            for cardinality in ("single", "repeated"):
                assert cache.read(original, session, screen, anchor,
                                  cardinality=cardinality, text_fallback=fallback) == (
                    original(session, screen, anchor, cardinality=cardinality,
                             text_fallback=fallback))
    assert cache.stats["atom_hits"] == 0
    unknown = vision_session.Anchor(np.zeros((8, 8, 3), dtype=np.uint8),
                                    anchor.region, anchor.threshold, anchor.reference_size)
    for _ in range(2):
        assert cache.read(original, session, screen, unknown).truth is (
            vision_session.EvidenceTruth.UNKNOWN)
    assert cache.stats["atom_unretained"] == 2


def test_native_atom_verify_and_capacity():
    from auto_game_unified.core import vision_session
    from auto_game_unified.tests.replay_vision_cache import NativeObservationCache

    rng = np.random.default_rng(107)
    screen = rng.integers(0, 256, (24, 32, 3), dtype=np.uint8)
    anchor = vision_session.Anchor(screen[4:12, 5:13].copy(), (0, 0, 32, 24),
                                   0.99, (32, 24))
    session = vision_session.VisionSession()
    original = vision_session.VisionSession.read_native_atom
    cache = NativeObservationCache(verify=True, max_entries=1)
    cache.begin_case()
    cache.read(original, session, screen, anchor)
    with pytest.raises(AssertionError, match="diverged"):
        cache.read(lambda *a, **kw: None, session, screen, anchor)
    cache.read(original, session, screen, anchor, cardinality="repeated")
    assert len(cache.entries) == 1
    assert cache.stats["atom_evictions"] == 1
