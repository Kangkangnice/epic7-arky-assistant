import os

import cv2
import numpy as np
import pytest
from PIL import Image


def test_fixture_loaders_share_a_byte_budget_and_return_independent_images(tmp_path):
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    screen = tmp_path / "screen.png"
    Image.new("RGB", (16, 16), (10, 20, 30)).save(screen)
    cache = FixtureImageCache(tmp_path, 1_200)

    bgr = cache.imread(screen)
    assert bgr[0, 0].tolist() == [30, 20, 10]
    bgr[0, 0] = 0
    assert cache.imread(screen)[0, 0].tolist() == [30, 20, 10]

    pil = cache.open(screen)
    pil.putpixel((0, 0), (0, 0, 0))
    assert cache.open(screen).getpixel((0, 0)) == (10, 20, 30)
    assert cache.retained_bytes == 16 * 16 * 4

    rgb = cache.read_rgb_fixture(screen)
    assert rgb[0, 0].tolist() == [10, 20, 30]
    rgb[0, 0] = 0
    assert cache.read_rgb_fixture(screen)[0, 0].tolist() == [10, 20, 30]
    assert cache.retained_bytes == 16 * 16 * 3

    older_stamp = screen.stat()
    Image.new("RGB", (16, 16), (1, 2, 3)).save(screen)
    os.utime(screen, ns=(older_stamp.st_atime_ns, older_stamp.st_mtime_ns + 2_000_000_000))
    assert cache.read_rgb_fixture(screen)[0, 0].tolist() == [1, 2, 3]


def test_fixture_cache_bypasses_nonfixtures_and_preserves_real_decoding(tmp_path):
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    screen = fixtures / "screen.png"
    outside = tmp_path / "outside.png"
    Image.new("RGB", (2_000, 1_200), (10, 20, 30)).save(screen)
    Image.new("RGB", (10, 10), (10, 20, 30)).save(outside)
    cache = FixtureImageCache(fixtures, 0)
    assert cache.read_rgb_fixture(screen).shape == (1_132, 1_982, 3)
    assert cache.retained_bytes == 0

    cache = FixtureImageCache(fixtures, 1_200)
    with cache.open(outside) as image:
        assert image.format == "PNG"
    assert np.array_equal(cache.imread(outside), cv2.imread(str(outside)))
    assert cache.retained_bytes == 0


def test_full_and_cropped_replays_keep_their_own_dimensions(tmp_path):
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    screen = tmp_path / "screen.png"
    Image.new("RGB", (2_000, 1_200)).save(screen)
    cache = FixtureImageCache(tmp_path, 16 * 1024**2)

    assert cache.read_rgb_fixture(screen).shape == (1_132, 1_982, 3)
    assert cache.read_rgb_fixture(screen, crop_to_reference=False).shape == (1_200, 2_000, 3)
    assert cache.read_rgb_fixture(screen).shape == (1_132, 1_982, 3)


def test_pytest_limits_the_opencv_thread_pool():
    assert cv2.getNumThreads() == 1


def test_png_fixture_selection_checks_dimensions_without_decoding_pixels(tmp_path, monkeypatch):
    from auto_game_unified.tests.fixture_images import png_fixtures_of_size

    matching = tmp_path / "nested" / "matching.png"
    matching.parent.mkdir()
    Image.new("RGB", (6, 9)).save(matching)
    Image.new("RGB", (9, 6)).save(tmp_path / "landscape.png")
    rotated = tmp_path / "rotated.png"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (9, 6)).save(rotated, exif=exif)
    (tmp_path / "broken.png").write_bytes(b"broken")

    def unexpected_load(image):
        raise AssertionError("selecting fixture paths should only inspect PNG headers")

    monkeypatch.setattr(Image.Image, "load", unexpected_load)
    assert list(png_fixtures_of_size(tmp_path, (6, 9))) == [matching, rotated]


def test_named_frame_replay_loads_each_frame_once_and_holds_the_last():
    from auto_game_unified.tests.fixture_images import named_frame_replay

    loaded = []

    def load(name):
        loaded.append(name)
        return np.zeros((2, 2, 3), dtype=np.uint8)

    start, capture = named_frame_replay(load, ("start", "start", "end"))
    assert loaded == ["start", "end"]
    assert capture() is start
    assert capture() is start
    last = capture()
    assert last is not start
    assert capture() is last


def test_readonly_rgb_cache_shares_immutable_pixels_and_preserves_mutable_contract(tmp_path):
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    screen = tmp_path / "中文截图.png"
    Image.new("RGB", (16, 16), (10, 20, 30)).save(screen)
    cache = FixtureImageCache(tmp_path, 4096)
    frozen = cache.read_rgb_fixture(screen, readonly=True)
    assert cache.read_rgb_fixture(screen, readonly=True) is frozen
    assert frozen[0, 0].tolist() == [10, 20, 30]
    assert not frozen.flags.writeable
    with pytest.raises(ValueError):
        frozen[0, 0] = 0
    with pytest.raises(ValueError):
        frozen.setflags(write=True)
    with pytest.raises(ValueError):
        frozen.base.setflags(write=True)
    mutable = cache.read_rgb_fixture(screen)
    mutable[:] = 0
    assert np.array_equal(cache.read_rgb_fixture(screen), frozen)
    assert cache.readonly_hits == 1
    assert cache.readonly_hit_bytes == frozen.nbytes
    assert cache.readonly_freeze_bytes == frozen.nbytes
    assert cache.retained_bytes == 2 * frozen.nbytes
    stamp = screen.stat()
    Image.new("RGB", (16, 16), (1, 2, 3)).save(screen)
    os.utime(screen, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
    assert cache.read_rgb_fixture(screen, readonly=True)[0, 0].tolist() == [1, 2, 3]
    assert frozen[0, 0].tolist() == [10, 20, 30]


@pytest.mark.parametrize("budget", [0, 16, 4096])
def test_readonly_rgb_preserves_pixels_even_without_cache_admission(tmp_path, budget):
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    screen = tmp_path / "frame.png"
    Image.new("RGB", (12, 8), (5, 6, 7)).save(screen)
    cache = FixtureImageCache(tmp_path, budget)
    frame = cache.read_rgb_fixture(screen, crop_to_reference=False, readonly=True)
    assert np.array_equal(frame, cache.read_rgb_fixture(screen, crop_to_reference=False))
    assert not frame.flags.writeable
    assert cache.retained_bytes <= budget


def test_readonly_rgb_cache_obeys_shared_budget_and_crop_policy(tmp_path):
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    screen = tmp_path / "wide.png"
    Image.new("RGB", (2000, 1200)).save(screen)
    cache = FixtureImageCache(tmp_path, 8 * 1024**2)
    cropped = cache.read_rgb_fixture(screen, readonly=True)
    full = cache.read_rgb_fixture(screen, crop_to_reference=False, readonly=True)
    assert full.shape == (1200, 2000, 3)
    assert cropped.shape == (1132, 1982, 3)
    assert np.array_equal(cropped, full[:1132, :1982])
    assert cache.retained_bytes == full.nbytes
