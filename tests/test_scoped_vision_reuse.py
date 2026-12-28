"""Tests of the bounded, explicitly qualified test-only reuse policy."""
import cv2
import numpy as np

from auto_game_unified.tests.scoped_vision_reuse import exact_response, scope_for


def test_scope_is_exact_and_never_replaces_unqualified_matcher_tests():
    assert scope_for("tests/test_labyrinth_stone.py::test_example") == "source"
    assert scope_for("auto_game_unified/tests/test_blacksmith_runner.py::test_example") == "response"
    assert scope_for("tests/test_default_raw_cutover_gate.py::test_default_blacksmith_sale_in_original_pixels[pc]") == "response"
    assert scope_for("tests/test_default_raw_cutover_gate.py::test_some_other_blacksmith_case[pc]") == "source"
    assert scope_for("tests/test_knights_donation.py::test_example") == "source"
    assert scope_for("tests/test_arena_raw_settlement_slice.py::test_example") == "source"
    assert scope_for("tests/test_pet_adoption.py::test_example") is None
    assert scope_for("tests/test_world_boss_content_team.py::test_example") is None
    assert scope_for("tests/test_matcher.py::test_example") is None
    assert scope_for("tests/test_vision_backend_parity.py::test_example") is None


def test_exact_response_copy_isolation_changed_pixels_and_mask_bypass():
    # Tiny synthetic inputs test cache contract only, not gameplay recognition.
    image = np.arange(64, dtype=np.uint8).reshape(8, 8)
    template = image[1:4, 1:4].copy()
    method = cv2.TM_SQDIFF
    real = cv2.matchTemplate
    before = real(image, template, method)
    mask = np.ones_like(template, dtype=np.uint8)
    masked = real(image, template, method, mask=mask)
    with exact_response("reuse"):
        first = cv2.matchTemplate(image, template, method)
        first[:] = -999
        second = cv2.matchTemplate(image, template, method)
        assert np.array_equal(second, before)
        second[:] = -999
        assert np.array_equal(cv2.matchTemplate(image, template, method), before)
        assert np.array_equal(cv2.matchTemplate(image, template, method, mask=mask), masked)
        assert np.array_equal(cv2.matchTemplate(image=image, templ=template, method=method), before)
        image[0, 0] = 255
        assert np.array_equal(cv2.matchTemplate(image, template, method), real(image, template, method))
    assert cv2.matchTemplate is real
