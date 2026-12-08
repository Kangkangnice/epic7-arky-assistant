"""OCR probe must observe every invocation and preserve its real result."""
import numpy as np
import pytest

from auto_game_unified.tests.ocr_probe import OCRProbe


class Engine:
    pass


def test_equal_input_always_executes_real_ocr_and_reports_divergence():
    probe = OCRProbe(content=True)
    engine = Engine()
    image = np.zeros((10, 10, 3), dtype=np.uint8)
    results = [([[[1, 2], "text", 0.9]], [0.1]),
               ([[[1, 2], "text", 0.9]], [0.2]),
               ([[[1, 2], "other", 0.9]], [0.3])]
    calls = []

    def actual(*args, **kwargs):
        value = results[len(calls)]
        calls.append(value)
        return value

    for result in results:
        assert probe.call(actual, engine, image.copy()) is result
    assert len(calls) == 3
    assert probe.counts["first_positive"] == 1
    assert probe.counts["repeat_positive"] == 2
    assert probe.counts["repeat_equal"] == 1
    assert probe.counts["repeat_divergent"] == 1


def test_engine_lifetime_options_and_pixels_are_distinct():
    probe = OCRProbe(content=True)
    first, second = Engine(), Engine()
    image = np.zeros((5, 5), dtype=np.uint8)

    def actual(*args, **kwargs):
        return [["result"]], [0.1]

    probe.call(actual, first, image)
    probe.call(actual, second, image)
    probe.call(actual, first, image, use_det=False)
    probe.call(actual, first, image + 1)
    probe.call(actual, first, image.copy())
    assert probe.counts["first_positive"] == 4
    assert probe.counts["repeat_equal"] == 1


def test_empty_mutated_unsupported_and_capacity_are_not_reusable():
    probe = OCRProbe(content=True, max_keys=1)
    engine = Engine()
    image = np.zeros((5, 5), dtype=np.uint8)

    def positive(*args, **kwargs):
        return [["result"]], [0.1]

    def mutate(engine, image):
        image[:] = 1
        return positive()

    probe.call(positive, engine, image)
    probe.call(positive, engine, image + 1)
    probe.call(lambda *args: (None, None), engine, image)
    probe.call(mutate, engine, image)
    probe.call(positive, engine, "path.png")
    assert probe.counts["untracked_capacity"] == 1
    assert probe.counts["empty_or_unsupported_output"] == 1
    assert probe.counts["mutated_input"] == 1
    assert probe.counts["unsupported"] == 1
    assert probe.counts["repeat_positive"] == 0


def test_timing_mode_does_not_fingerprint_and_errors_propagate():
    probe = OCRProbe()
    engine = Engine()

    def fail(*args):
        raise RuntimeError("inference failed")

    with pytest.raises(RuntimeError, match="inference failed"):
        probe.call(fail, engine, None)
    assert probe.counts["errors"] == 1
    assert probe.timings["inference_ns"] > 0
    assert probe.report()["retained_keys"] == 0
