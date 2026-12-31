"""Bound the decoded pixels retained by offline screenshot replays."""

import os
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from functools import wraps
from itertools import groupby, repeat
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
from PIL import Image

from auto_game_unified.core.image_io import imread

# 夹具可能落在中文检出目录（例如安装路径里带中文）：``cv2.imread`` 读不了非 ASCII
# 路径（返回 None），统一走 ``core/image_io.py``。读不到仍然返回 None，
# 缓存键与命中判定都不变。
_IMREAD = imread
_OPEN = Image.open

def track_template_reads(monkeypatch, root: Path) -> list[Path]:
    """记录两种路径解码入口的实际模板读取，保留原读取行为。"""
    from auto_game_unified.core import matcher

    root = root.resolve()
    reads: list[Path] = []

    def track(reader):
        def read(filename, *args, **kwargs):
            try:
                path = Path(filename).resolve()
            except TypeError:
                return reader(filename, *args, **kwargs)
            if path.is_relative_to(root):
                reads.append(path.relative_to(root))
            return reader(filename, *args, **kwargs)

        return read

    monkeypatch.setattr(cv2, "imread", track(cv2.imread))
    monkeypatch.setattr(matcher, "_imdecode_bytes", track(matcher._imdecode_bytes))
    return reads


def story_fixture(name: str) -> np.ndarray:
    """主线夹具；跨路线共享判据可直接指定真实文件的相对路径。"""
    root = Path(__file__).parent / "fixtures"
    source = Path(name)
    stem = source.stem
    if source.parent != Path("."):
        path = root / source.with_suffix(".png")
    elif stem == "clear":
        path = root / "epic7_repeat/main_story_clear.png"
    elif stem == "results":
        path = root / "epic7_side_story/results.png"
    else:
        path = root / "epic7_story" / f"{stem}.png"
    return np.asarray(Image.open(path).convert("RGB"))


def png_fixtures_of_size(root: Path, size: tuple[int, int]) -> Iterator[Path]:
    """Select PNGs by their capture dimensions without decoding their pixels."""
    for path in sorted(root.rglob("*.png")):
        try:
            with _OPEN(path, formats=["PNG"]) as header:
                dimensions = header.size
                if "exif" in header.info and header.getexif().get(274) in (5, 6, 7, 8):
                    dimensions = dimensions[::-1]
        except OSError:
            continue
        if dimensions == size:
            yield path


def iter_named_frames(
    load: Callable[[str], np.ndarray], steps: Iterable[tuple[str, int]]
) -> Iterator[np.ndarray]:
    """Decode each consecutive run of the same frame once, as it is consumed."""
    for name, consecutive in groupby(steps, key=lambda step: step[0]):
        frame = load(name)
        for _, count in consecutive:
            yield from repeat(frame, count)


def named_frame_replay(
    load: Callable[[str], np.ndarray], names: tuple[str, ...]
) -> tuple[np.ndarray, Callable[[], np.ndarray]]:
    """Replay fixed captures in order, retaining one array per fixture name."""
    frames = {name: load(name) for name in dict.fromkeys(names)}
    sequence = iter(names)
    last = names[-1]

    def capture() -> np.ndarray:
        return frames[next(sequence, last)]

    return frames[names[0]], capture


class FixtureImageCache:
    def __init__(self, root: Path, budget_bytes: int):
        self.root = root
        self.budget_bytes = budget_bytes
        self.retained_bytes = 0
        self.hits = 0
        self.misses = 0
        self._entries = OrderedDict()
        self._lock = Lock()

    def _key(self, path, variant):
        if not self.budget_bytes:
            return None
        try:
            filename = Path(os.path.abspath(path))
            if not filename.is_relative_to(self.root):
                return None
            info = filename.stat()
        except (TypeError, ValueError, OSError):
            return None
        return filename, variant, info.st_mtime_ns, info.st_size

    def _read(self, key, decode):
        if key is None:
            return decode()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
        if entry is not None:
            self.hits += 1
            return entry[0].copy()

        image = decode()
        self.misses += 1
        if image is None or getattr(image, "is_animated", False):
            return image
        if isinstance(image, Image.Image):
            # Pillow stores common RGB images in four-byte pixel slots.
            size = image.width * image.height * 4
        else:
            size = image.nbytes
        if size > self.budget_bytes:
            return image
        with self._lock:
            previous = self._entries.pop(key, None)
            if previous is not None:
                self.retained_bytes -= previous[1]
            while self.retained_bytes + size > self.budget_bytes:
                _, (_, removed_size) = self._entries.popitem(last=False)
                self.retained_bytes -= removed_size
            self._entries[key] = (image, size)
            self.retained_bytes += size
        return image.copy()

    def imread(self, path, flags=cv2.IMREAD_COLOR):
        return self._read(self._key(path, ("cv2", flags)), lambda: _IMREAD(path, flags))

    def open(self, fp, mode="r", formats=None):
        key = self._key(fp, "pil") if mode == "r" and formats is None else None
        if key is None:
            return _OPEN(fp, mode, formats)

        def decode():
            image = _OPEN(fp)
            try:
                image.load()
            except Exception:
                image.close()
                raise
            return image

        try:
            return self._read(key, decode)
        except Exception:
            # Preserve lazy decoding when Pillow would report a damaged image on load.
            return _OPEN(fp)

    def read_rgb_fixture(self, path: Path):
        def decode():
            raw = _IMREAD(str(path), cv2.IMREAD_COLOR)
            assert raw is not None, f"缺夹具 {path}"
            return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)

        return self._read(self._key(path, "rgb"), decode)


def _fixture_cache_budget() -> int:
    if os.environ.get("EPIC7_TEST_FIXTURE_CACHE", "1") == "0":
        return 0
    mib = os.environ.get("EPIC7_TEST_FIXTURE_CACHE_MIB", "128")
    return max(0, int(mib)) * 1024**2


fixture_image_cache = FixtureImageCache(
    Path(__file__).resolve().parent / "fixtures",
    _fixture_cache_budget(),
)
read_rgb_fixture = fixture_image_cache.read_rgb_fixture


# Independent expected World Boss original game click points.
WORLD_BOSS_EXPECTED_CLICK_POINTS = {
    "open-team-select": (1781, 1000),   # 主页「选择队伍」
    "build-team": (1631, 986),         # 选择辅助队伍页「组成战斗队伍」
    "auto-configure": (246, 982),      # 配置队伍页「自动配置」
    "battle-start": (1376, 984),       # 配置队伍页「战斗开始」
    "open-level-reward": (1730, 984),  # 结算页「确认」→ 弹奖励
    "open-all-chests": (961, 942),      # 奖励弹窗「全部开启」
    "confirm-level-reward": (959, 942), # 奖励弹窗「确认」（同一按钮换字）
    "confirm-result": (1730, 984),     # 结算页「确认」→ 回主页
}


def require_original_frame(monkeypatch, *, allow_portrait=False):
    """Assert both captured and guarded frames retain native RGB dimensions."""
    from auto_game_unified.core.runtime import Runtime

    allowed = {(1080, 1920, 3)}
    if allow_portrait:
        allowed.add((1920, 1080, 3))

    def guarded_read(read):
        @wraps(read)
        def validate_shape(runtime):
            received = read(runtime)
            assert received.dtype == np.uint8
            assert received.shape in allowed, f"{read.__name__} published unsupported frame {received.shape}"
            return received

        return validate_shape

    # Check both backend captures and the frame actually returned after guards.
    for name in ("capture_unguarded", "capture"):
        monkeypatch.setattr(Runtime, name, guarded_read(getattr(Runtime, name)))
