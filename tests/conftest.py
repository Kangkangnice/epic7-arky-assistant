"""配置离线回放的图像缓存、OpenCV 线程数和用例隔离。"""

from __future__ import annotations

import ctypes
import os
import sys

import cv2
import pytest
from PIL import Image

from auto_game_unified.core import matcher
from auto_game_unified.core import account
from auto_game_unified.tests.fixture_images import fixture_image_cache


if fixture_image_cache.budget_bytes:
    cv2.imread = fixture_image_cache.imread
    Image.open = fixture_image_cache.open

# 测试入口已经能并行 pytest 进程。每个进程内的小块匹配用单线程更快。
cv2.setNumThreads(1)

# 匹配结果缓存：只影响测试进程，生产实跑不经过这里（见 core/matcher.py 的注释）。
if os.environ.get("EPIC7_MATCH_CACHE", "1") != "0":
    matcher.MATCH_CACHE_ENABLED = True


if sys.platform == "win32":
    _PSAPI = ctypes.WinDLL("psapi")
    _KERNEL32 = ctypes.WinDLL("kernel32")
    _KERNEL32.GetCurrentProcess.restype = ctypes.c_void_p

    def _release_working_set() -> None:
        """把本进程的工作集**交还系统**（页面进 standby，随时可被回收）。"""

        _PSAPI.EmptyWorkingSet(ctypes.c_void_p(_KERNEL32.GetCurrentProcess()))
else:

    def _release_working_set() -> None:
        return None


@pytest.fixture(autouse=True)
def _release_working_set_after_each_test():
    """每个用例收尾把工作集还回去（2026-12-02 实测，这是全量峰值的主因）。

    单进程跑完整套时，峰值不是某一处炸出来的，而是**一路爬**：前 138 条用例
    RSS 就从 77 MB 爬到 351 MB，而模板缓存 19.5 MB + 匹配缓存 410 条 + 夹具缓存
    30 MB 加起来只有约 50 MB —— 也就是说绝大部分是**已释放但还挂在工作集里**的页。
    分配器不会主动还页，Windows 也不会替一个还在跑的进程收走它们。

    实测同一组 9 个文件（138 条用例）：峰值 417 -> 169 MB，墙钟 40.17 -> 31.90 秒。
    变快的原因就是少换页 —— 本机空闲物理内存本来就只有几百 MB。

    ⚠️ 只改测试进程，生产不经过这里。低配机器上如果这段成了瓶颈，可以按
    ``EPIC7_TEST_TRIM_WS=0`` 关掉；那只会让峰值涨回去，不影响任何断言。
    """

    yield
    if os.environ.get("EPIC7_TEST_TRIM_WS", "1") != "0":
        _release_working_set()


@pytest.fixture(autouse=True)
def _isolate_account_env(monkeypatch):
    """账号是**进程级**环境变量，用例之间必须清干净。

    否则：某个用例走了一遍「整轮开跑顺手读账号」（``main._build_daily_probe_reading_account``），
    读到的昵称留在 ``os.environ`` 里；后面所有 ``save_countdown()`` 就会写到
    ``accounts/<那个名字>/`` 去 —— 单跑全绿、全量挂一片，典型的顺序依赖。
    ``monkeypatch`` 会在用例结束时把这两项恢复成「未设置」。
    """

    monkeypatch.delenv(account.ACCOUNT_ENV, raising=False)
    monkeypatch.delenv(account.ACCOUNT_RANK_ENV, raising=False)


@pytest.fixture(autouse=True)
def _isolate_matcher_backend():
    """每个用例都从「未经声明」的干净状态开始，把后端开关污染锁在用例内部。

    ``core/matcher.py::ACTIVE_BACKEND`` 是**进程级**开关：生产由
    ``main.py::run_mode()`` 在启动时按 ``window_backend`` 声明一次，单进程只服务
    一个后端。但集成用例（``test_main_story.py`` 等）会直接调 ``run_mode()``，
    默认 ``window_backend="emulator"`` 就把这个全局量留在 ``"emulator"`` 上；
    排在后面的 PC 专属用例（月塔扫尺寸兜底那两条）依赖默认 ``"pc"``，于是
    **单跑全绿、全量挂两条**。实测复现：``test_main_story.py +
    test_tower_evidence.py`` ⇒ 2 failed；中间夹一个会把开关重置回 ``"pc"`` 的
    ``test_matcher.py`` ⇒ 全绿 —— 典型的顺序依赖。

    所以每个用例前后都拨回默认 ``"pc"``（用例内部仍然可以随意调
    ``set_active_backend()`` 验证两种后端）。生产代码不受影响：本文件只在
    pytest 进程里加载。
    """
    matcher.set_active_backend("pc")
    try:
        yield
    finally:
        matcher.set_active_backend("pc")
