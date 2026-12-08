"""配置离线回放的图像缓存、OpenCV 线程数和用例隔离。"""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import sys
from pathlib import Path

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

# 只由正式 Windows 全量入口传入。取走路径，避免测试启动的辅助 pytest 写入同一份报告。
_METRICS_PATH = os.environ.pop("EPIC7_PYTEST_METRICS", None)


def pytest_configure(config):
    if importlib.util.find_spec("rapidocr_onnxruntime") is None:
        return
    from rapidocr_onnxruntime import utils

    # 固定版本 1.2.3 在这里创建 ORT 选项，RapidOCR 构造参数不传递线程设置。
    # 其他版本没有这个属性，跳过补丁：只影响测试耗时，不影响结论。
    if not hasattr(utils, "SessionOptions"):
        return
    new_session_options = utils.SessionOptions

    def single_thread_options():
        options = new_session_options()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        return options

    patch = pytest.MonkeyPatch()
    patch.setattr(utils, "SessionOptions", single_thread_options)
    config.add_cleanup(patch.undo)


def pytest_unconfigure(config):
    if _METRICS_PATH is None or sys.platform != "win32":
        return
    import psutil

    process = psutil.Process()
    memory = process.memory_info()
    cpu = process.cpu_times()
    Path(_METRICS_PATH).write_text(json.dumps({
        "pid": process.pid,
        "peak_wset_bytes": memory.peak_wset,
        "peak_commit_bytes": memory.peak_pagefile,
        "page_faults": memory.num_page_faults,
        "cpu_seconds": cpu.user + cpu.system,
    }), encoding="utf-8")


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


def pytest_sessionfinish(session, exitstatus):
    if os.environ.get("EPIC7_TEST_CACHE_STATS") == "1":
        c = fixture_image_cache
        print(
            f"[fixture-cache] budget={c.budget_bytes // 1024**2}MiB "
            f"hits={c.hits} misses={c.misses} "
            f"retained={c.retained_bytes // 1024**2}MiB"
        )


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


@pytest.fixture(scope="session")
def replay_template_decode_cache():
    """Create a shared bounded decode experiment only when explicitly selected."""
    mode = os.environ.get("EPIC7_REPLAY_VISION_CACHE", "off")
    if mode not in {"decode-verify", "decode-reuse"}:
        return None
    from auto_game_unified.tests.replay_vision_cache import ReplayVisionCache

    return ReplayVisionCache(verify=mode == "decode-verify")


@pytest.fixture(scope="session")
def replay_native_observation_cache():
    mode = os.environ.get("EPIC7_REPLAY_VISION_CACHE", "off")
    if mode not in {"atom-verify", "atom-reuse"}:
        return None
    from auto_game_unified.tests.replay_vision_cache import NativeObservationCache

    return NativeObservationCache(verify=mode == "atom-verify")


@pytest.fixture
def replay_vision_cache(replay_template_decode_cache, replay_native_observation_cache, request):
    """Explicit experimental fixture for complete business orchestration only."""
    mode = os.environ.get("EPIC7_REPLAY_VISION_CACHE", "off")
    probe_mode = os.environ.get("EPIC7_REPLAY_MATCH_PROBE", "off")
    ocr_mode = os.environ.get("EPIC7_REPLAY_OCR_PROBE", "off")
    if ocr_mode != "off":
        if mode != "off" or probe_mode != "off" or ocr_mode not in {"timing", "content"}:
            pytest.fail("OCR probe requires an isolated timing or content experiment")
        from auto_game_unified.tests.ocr_probe import OCRProbe

        probe = OCRProbe(content=ocr_mode == "content")
        with pytest.MonkeyPatch.context() as patch:
            probe.install(patch)
            try:
                yield
            finally:
                print("[ocr-probe] " + json.dumps(probe.report()), flush=True)
        return
    if probe_mode != "off":
        if mode != "off" or probe_mode not in {"timing", "content"}:
            pytest.fail("Match probe requires an isolated timing or content experiment")
        from auto_game_unified.tests.match_probe import MatchProbe

        probe = MatchProbe(content=probe_mode == "content")
        with pytest.MonkeyPatch.context() as patch:
            probe.install(patch)
            try:
                yield
            finally:
                print("[match-probe] " + json.dumps(probe.report()), flush=True)
        return
    if mode == "off":
        yield
        return
    if mode not in {"verify", "reuse", "strict-verify", "strict-reuse",
                    "prepare-verify", "prepare-reuse",
                    "early-verify", "early-reuse", "resize-verify", "resize-reuse",
                    "decode-verify", "decode-reuse", "atom-verify", "atom-reuse"}:
        pytest.fail(f"Invalid replay vision cache experiment: {mode}")
    from auto_game_unified.tests.replay_vision_cache import (
        ReplayVisionCache, StrictResultCache,
    )

    if mode.startswith("atom-"):
        # Explicit complete replay only; never intercept independent visual,
        # missing-evidence, or fault-injection cases in these same modules.
        allowed = {
            "test_world_boss_default_two_battles_receipt_and_closeout",
            "test_world_boss_default_two_battle_receipts",
            "test_penguin_purchase_default_fifty_receipt_and_closeout",
            "test_craft_equipment_default_ten_item_receipt_and_closeout",
            "test_real_daily_combo_waits_for_lobby_before_next_route",
            "test_pet_adoption_default_no_purchase_receipt_and_closeout",
            "test_sanctuary_default_claim_receipts_and_closeout",
            "test_story_default_battle_to_reward_and_next_stage",
            "test_arena_default_battle_to_result_receipt",
            "test_knights_donation_default_support_and_weekly_receipts",
            "test_moonlight_theater_default_free_ticket_watch_and_reward_receipt",
            "test_side_story_default_exhausted_entry_terminal",
        }
        if getattr(request.node, "originalname", None) not in allowed:
            yield
            return
        atom = replay_native_observation_cache
        assert atom is not None
        atom.begin_case()
        before = atom.stats.copy()
        with pytest.MonkeyPatch.context() as patch:
            atom.install(patch)
            yield
        stats = {key: value - before[key] for key, value in atom.stats.items()
                 if key != "atom_peak_entries"}
        stats["atom_peak_entries"] = atom.stats["atom_peak_entries"]
    elif mode.startswith("decode-"):
        cache = replay_template_decode_cache
        assert cache is not None
        before = cache.stats.copy()
        with pytest.MonkeyPatch.context() as patch:
            cache.install_template_decode(patch)
            yield
        stats = {"retained_payload_bytes": cache.retained_bytes,
                 **{key: value - before[key] for key, value in cache.stats.items()}}
    elif mode.startswith("strict-"):
        strict = StrictResultCache(verify=mode == "strict-verify")
        with pytest.MonkeyPatch.context() as patch:
            strict.install(patch)
            yield
        stats = strict.stats
    else:
        cache = ReplayVisionCache(verify=mode in {
            "verify", "prepare-verify", "early-verify", "resize-verify",
        })
        with pytest.MonkeyPatch.context() as patch:
            if mode.startswith("prepare-"):
                cache.install_prepare(patch)
            elif mode.startswith("early-"):
                cache.install_early_best(patch)
            elif mode.startswith("resize-"):
                cache.install_resize(patch)
            else:
                cache.install(patch)
            yield
        stats = {"peak_payload_bytes": cache.peak_bytes, **cache.stats}
    print("[replay-vision-cache] " + json.dumps({"mode": mode, **stats}), flush=True)
