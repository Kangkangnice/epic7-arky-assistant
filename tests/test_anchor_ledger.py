"""P0 锚点台账的离线护栏：只验登记点集合、分类顺序与并行拼装，不跑全库量分。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import matcher
from auto_game_unified.tools import report_anchor_ledger as ledger


def test_ledger_loads_rgb_from_non_ascii_path(tmp_path):
    path = tmp_path / "验收画面.png"
    Image.new("RGB", (3, 2), (101, 35, 7)).save(path)

    loaded = ledger.load_rgb(path)

    assert loaded is not None
    assert loaded.shape == (2, 3, 3)
    np.testing.assert_array_equal(loaded[0, 0], [101, 35, 7])
    assert ledger.load_rgb(tmp_path / "缺失.png") is None




def test_whitelist_names_are_all_in_the_ledger():
    anchors = ledger.build_anchors()
    names = {anchor.name for anchor in anchors}
    whitelist = set(matcher.SMOOTH_FALLBACK_ANCHORS) | set(matcher.SCALE_FALLBACK_ANCHORS)
    assert len(whitelist) == 28
    assert whitelist <= names


def test_same_name_preserves_distinct_route_evidence():
    anchors = {(a.route, a.name): a for a in ledger.build_anchors()}
    assert anchors["world_boss", "result_title"].shared == "world_boss/result_title.png"
    assert anchors["craft_equipment", "result_title"].shared == "craft_equipment/result_title.png"
    assert anchors["navigation", "arena_ready"].threshold == anchors["arena", "list_ready"].threshold
    assert anchors["navigation", "lobby_story"].threshold == .80
    assert anchors["arena", "auto_off"].mode == "raw"
    assert anchors["tower", "auto_off"].mode == "white_mask"


def test_ledger_rejects_forbidden_production_resources(tmp_path, monkeypatch):
    (tmp_path / "PC").mkdir()
    monkeypatch.setattr(ledger, "TEMPLATES", tmp_path)
    with pytest.raises(RuntimeError, match="PC 覆盖"):
        ledger.build_anchors()


def test_registration_points_have_no_duplicates():
    anchors = ledger.build_anchors()
    assert len({anchor.key for anchor in anchors}) == len(anchors)
    assert all((ledger.TEMPLATES / anchor.shared).is_file() for anchor in anchors)


def test_backend_rule_uses_explicit_markers_only():
    assert ledger.backend_of(ledger.ROOT / "tests/fixtures/epic7_story_pc/lobby_pc_live_20261108.png") == "pc"
    assert ledger.backend_of(ledger.ROOT / "tests/fixtures/epic7_story/lobby.png") == "emu"
    assert ledger.backend_of(ledger.ROOT / "runtime_diagnostics/desktop_worker/20261128_093635_x.png") == "pc"
    assert ledger.backend_of(ledger.ROOT / "tests/fixtures/epic7_arena/rank_promotion_pc_live_20261103.png") == "pc"


def test_frame_pool_is_sorted_and_original_size_filtered():
    frames = ledger.frame_pool()
    assert frames == sorted(frames, key=lambda path: path.relative_to(ledger.ROOT).as_posix())
    assert frames, "帧池为空：正例/负例都无从谈起"
    backends = {ledger.backend_of(path) for path in frames}
    assert backends == {"pc", "emu"}


def test_frame_pool_skips_bad_and_non_original_size_images(tmp_path, monkeypatch):
    good = tmp_path / "good.png"
    Image.new("RGB", (1920, 1080)).save(good)
    wrong = tmp_path / "wrong.png"
    Image.new("RGB", (960, 540)).save(wrong)  # Same aspect ratio does not make an original frame.
    oversized = tmp_path / "oversized.png"
    Image.new("RGB", (1921, 1080)).save(oversized)
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not a png")
    monkeypatch.setattr(ledger, "FRAME_ROOTS", (tmp_path,))
    monkeypatch.setattr(ledger, "ROOT", tmp_path)

    assert ledger.frame_pool() == [good]
    assert ledger.frame_inventory() == ([good], [oversized])


def test_frame_pool_reads_png_headers_without_decoding_pixels(monkeypatch):
    from PIL import ImageFile

    decoded: list[str] = []
    original_load = ImageFile.ImageFile.load

    def tracking_load(self, *args, **kwargs):
        decoded.append(str(getattr(self, "filename", "?")))
        return original_load(self, *args, **kwargs)

    monkeypatch.setattr(ImageFile.ImageFile, "load", tracking_load)

    frames = ledger.frame_pool()

    assert frames
    assert decoded == [], "frame_pool 读取尺寸时不应解码像素（应只读 PNG 头）"


def _metrics(**overrides):
    values = dict(threshold=0.85, shared_exists=True, overlay_exists=True, has_pc_positive=True,
                  pc_overlay=0.99, pc_shared=0.80, raw_positive=0.98, white_positive=0.95,
                  smooth_positive=0.95, raw_negative=0.50, white_negative=0.50,
                  smooth_negative=0.50, gap=0.10, scale_positive=0.97, scale_negative=0.50,
                  pc_positive_count=3, emu_positive_count=2)
    values.update(overrides)
    return ledger.Metrics(**values)


def test_classification_is_ordered_and_stops_at_first_hit():
    # D 最先：即使其它条件都满足，也先判「无共享证据」。
    assert _metrics(shared_exists=False).category == "D"
    assert "无共享同名模板" in _metrics(shared_exists=False).reason
    # 帧不足优先于 E/A/B/C。
    assert _metrics(has_pc_positive=False).category == "X"
    assert "缺 PC 正例帧" in _metrics(has_pc_positive=False).reason
    # E 先于 A：覆盖版比共享版差超过 0.02。
    assert _metrics(pc_overlay=0.70, pc_shared=0.75).category == "E"
    assert _metrics(pc_overlay=0.74, pc_shared=0.75).category == "A"
    # A 先于 B/C。
    assert _metrics().category == "A"
    # 原样余量不足 ⇒ B；表示与尺度都不够 ⇒ X。
    assert _metrics(raw_positive=0.86, white_positive=0.95, scale_positive=0.80).category == "B"
    assert _metrics(raw_positive=0.86, white_positive=0.86, smooth_positive=0.86,
                    scale_positive=0.90).category == "C"
    fallback = _metrics(raw_positive=0.86, white_positive=0.86, smooth_positive=0.86,
                        scale_positive=0.86)
    assert fallback.category == "X"
    assert "A/B/C 门槛均未满足" in fallback.reason


def test_category_letters_are_only_the_six_defined_ones():
    seen = {_metrics().category, _metrics(shared_exists=False).category,
            _metrics(has_pc_positive=False).category,
            _metrics(pc_overlay=0.70, pc_shared=0.75).category,
            _metrics(raw_positive=0.86, white_positive=0.95, scale_positive=0.80).category,
            _metrics(raw_positive=0.86, white_positive=0.86, smooth_positive=0.86,
                    scale_positive=0.90).category}
    assert seen == {"A", "B", "C", "D", "E", "X"}


def test_missing_threshold_is_not_silently_guessed():
    assert _metrics(threshold=None).category == "X"
    assert "缺判据声明" in _metrics(threshold=None).reason


def test_threshold_sensitivity_reuses_the_same_measurement():
    item = _metrics(raw_positive=0.95, raw_negative=0.74, gap=0.10)
    assert item.category == "A"
    assert item.decision(0.87)[0] == "A"
    assert item.decision(0.91)[0] == "B"  # 原样余量不够，落到白膜兜底
    assert item.threshold == 0.85  # 不改声明值


def test_run_keeps_frame_order_across_chunks(monkeypatch):
    frames = [Path(f"f{index}.png") for index in range(7)]

    def fake_chunk(task):
        specs, paths = task
        scores = np.zeros((len(specs), len(paths)), dtype=np.float32)
        for column, path in enumerate(paths):
            scores[:, column] = float(Path(str(path)).stem[1:])
        return scores, np.zeros((len(specs), len(paths), 2), dtype=np.int32)

    monkeypatch.setattr(ledger, "_match_chunk", fake_chunk)
    monkeypatch.setattr(ledger, "CHUNK_SIZE", 3)
    scores, centers = ledger._run([("t", (0, 0, 10, 10), 1.0, "raw")], frames, 1)
    assert scores[0].tolist() == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    assert centers.shape == (1, 7, 2)


def test_csv_columns_are_frozen():
    assert ledger.CSV_COLUMNS == (
        "路线", "锚点", "模板", "共享版", "覆盖版", "用途", "阈值",
        "S+_pc", "S+_emu", "S-", "m", "e", "g", "表示", "尺度", "类别", "正例帧", "备注",
    )


def test_frozen_constants_match_the_doc():
    assert (ledger.MARGIN_A, ledger.EXCLUSIVE_A, ledger.GAP_A) == (0.05, 0.10, 0.05)
    assert (ledger.MARGIN_BC, ledger.EXCLUSIVE_BC) == (0.03, 0.05)
    assert ledger.EXPIRED_E == 0.02
    assert ledger.SCALES == tuple(round(0.94 + 0.01 * i, 2) for i in range(13))

