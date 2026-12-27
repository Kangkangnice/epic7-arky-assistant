r"""P0 锚点台账：把 149 张 PC 覆盖图 + matcher 两个白名单合并成登记点，逐帧量分并按
``docs/VISION_ROLLOUT.md`` §3.3 分类。

用法（工作目录 ``D:\AI\codex\auto_game``）::

    .venv\Scripts\python.exe -m auto_game_unified.tools.report_anchor_ledger
    .venv\Scripts\python.exe -m auto_game_unified.tools.report_anchor_ledger --workers 12

只读仓库资产；不改 ``templates/**``、不改业务代码、不改判据、不删图、不调阈值；
不跑实机、不点击游戏、不启动模拟器、不采新图。

口径（与 ``docs/VISION_ROLLOUT.md`` §3 一致，逐条写死，不受环境变量影响）
--------------------------------------------------------------------
帧池
    ``tests/fixtures/**`` 与 ``runtime_diagnostics/**`` 下的 1920×1080 横屏游戏原图。
    非原图尺寸的完整画面单独登记为未验项；社区竖屏不在本工具横屏审计范围内。
平台
    只看路径标记，不猜：出现 ``desktop_worker`` / ``pc_pages`` / 以 ``_pc`` 结尾的目录片段，
    或路径片段里有 ``pc``，或文件名含 ``_pc`` ⇒ PC 帧；其余一律模拟器帧。
    「不许用模拟器帧冒充 PC 帧」是硬约束，所以这里宁可漏判也不放宽。
正例帧
    某锚点在声明口径（``AtomEvidence.match_mode``，缺省 raw）、声明阈值 T 下，
    共享版与覆盖版里任一版本得分 ≥ T 的帧；其余同池帧即该锚点的负例。
    P(a) 用「两个版本取最高」定义，是为了让「覆盖图更差」的锚点也能被判成 E，
    而不是因为覆盖版不过阈就先掉进 X。
度量
    ``S(f,a,r,s)`` = 声明区域内的最高分（TM_CCOEFF_NORMED），实现直接调用
    ``core.matcher.find_best_template`` —— 与本仓判据逐字节同一口径。
    ``S+_pc`` / ``S+_emu`` = P(a) 里 PC / 模拟器帧上的最高分（判类只看 PC，因为 P0
    要回答的是「PC 上关掉覆盖图还能不能认出」）；``S-`` = 负例集最高分；
    ``m = S+_pc - T``；``e = T - S-``；``g`` = 同一帧同一表示下前两名分差
    （抑制半径 40px，与 ``find_all_templates`` 一致）。
    ``S+_pc`` / ``S-`` / ``m`` / ``e`` 一律取最终判类所用的表示与尺度，四列互相自洽。
分类
    严格按 §3.3 顺序、命中即停：
        1 D 无共享证据   共享同名模板不存在（只有 pc/ 文件）
        2 E 覆盖图过期   有覆盖图且 S+_pc(覆盖版) < S+_pc(共享版) − 0.02
        3 A 直接可用     S+(raw,1.00) ≥ T+0.05 且 S- < T−0.10 且 g ≥ 0.05
        4 B 需换表示     max{S+(白膜), S+(低通 σ=2.0)} ≥ T+0.03 且 S- < T−0.05
        5 C 需换尺度     s∈[0.94,1.06] 步长 0.01 内 S+ ≥ T+0.03 且 S- < T−0.05
        6 X 待采帧       无 PC 正例帧（或 A/B/C 门槛全部不满足）
    第 6 条是兜底：§3.3 只定义六类，A/B/C 全不满足时没有第七类可用，落到 X 并在
    备注里写清是哪一项门槛没够（余量 / 排他 / 歧义 / 缺帧），不新增类别。
    声明阈值都找不到的锚点只可能出现在 D 之后，同样记 X 并写明「缺判据声明」。

产物（两处内容逐字节一致：仓库 ``runtime_logs/`` 与工作目录 ``runtime_logs/``）
    ``anchor_ledger.csv``            固定 18 列，逐登记点一行
    ``anchor_ledger_summary.md``     总数 / 分布 / X 缺帧说明 / 阈值 ±0.02 敏感性 /
                                     固定种子抽检 20 条（锚点名 + S+ + 命中坐标）
    ``anchor_ledger_negatives.txt``  冻结负例清单：帧池索引表 + 逐锚点正例索引，
                                     负例 = 帧池 − 正例（可完全还原）

可重现
    同一命令跑两次，CSV 逐字节一致：帧池按相对路径排序、登记点按 (路线, 锚点, 模板)
    排序、浮点统一 ``%.4f``、并行只按帧分块且按块序拼回、不写时间戳。
    ``--workers`` 只影响耗时，不影响结果。
"""

from __future__ import annotations

import csv
import functools
import inspect
import random
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from auto_game_unified.core.frame_geometry import PORTRAIT_SIZE, RENDER_SIZE, require_render_frame
from auto_game_unified.core import matcher
from auto_game_unified.games.epic7 import (
    activity_story,
    global_popups,
    home_return,
    navigation,
    side_story,
    story,
    world_boss,
)
from auto_game_unified.games.epic7.evidence import (
    achievement,
    arena,
    craft_equipment,
    expedition,
    hero_synthesis,
    knights_donation,
    labyrinth_stone,
    moonlight_theater,
    penguin_purchase,
    pet_adoption,
    sanctuary,
    shop_refresh,
    story as story_evidence,
    tower,
    world_boss as world_boss_evidence,
)
from auto_game_unified.games.epic7.evidence.common import AtomEvidence, EvidenceProfile
from auto_game_unified.games.epic7.template_paths import PC_SUBDIR

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FRAME_ROOTS = (ROOT / "tests" / "fixtures", ROOT / "runtime_diagnostics")
OUT_DIRS = (ROOT / "runtime_logs", ROOT.parent / "runtime_logs")

MODES = (matcher.MATCH_MODE_RAW, matcher.MATCH_MODE_WHITE_MASK, matcher.MATCH_MODE_SMOOTH)
MODE_INDEX = {mode: index for index, mode in enumerate(MODES)}
SCALES = tuple(round(0.94 + 0.01 * i, 2) for i in range(13))  # §3.3 C：0.94~1.06

# §3.3 的阈值常量，P0 冻结点（同时写进 summary）。
MARGIN_A = 0.05
EXCLUSIVE_A = 0.10
GAP_A = 0.05
MARGIN_BC = 0.03
EXCLUSIVE_BC = 0.05
EXPIRED_E = 0.02
SENSITIVITY = 0.02

SAMPLE_SEED = 20261128
SAMPLE_SIZE = 20
CHUNK_SIZE = 24
NEGATIVE_GAP = 40  # find_all_templates 的默认 min_gap

CSV_COLUMNS = (
    "路线", "锚点", "模板", "共享版", "覆盖版", "用途", "阈值",
    "S+_pc", "S+_emu", "S-", "m", "e", "g", "表示", "尺度", "类别", "正例帧", "备注",
)

SUFFIXES = ("_title", "_close", "_button", "_confirm", "_cancel", "_ok", "_icon",
            "_message", "_entry", "_tab", "_ended", "_selected", "_label")

EVIDENCE_MODULES = (
    achievement, arena, craft_equipment, expedition, hero_synthesis,
    knights_donation, labyrinth_stone, moonlight_theater, penguin_purchase,
    pet_adoption, sanctuary, shop_refresh, story_evidence, tower, world_boss_evidence,
)
CODE_MODULES = (
    navigation, global_popups, side_story, activity_story, world_boss,
    story, home_return, arena,
)

# 导航层锚点：区域取自 Epic7Navigator._REGIONS，阈值取自 ARENA_THRESHOLDS /
# STORY_THRESHOLDS / _locate 的默认值；白膜名单里的走白膜口径。
NAV_ALIASES = {
    "arena_ready": "list_ready.png",  # navigation.py：arena_ready 加载共享根的 list_ready.png
    "tower_home": "tower/home_enter.png",  # 导航与月塔路线共用入场模板
}
# 弹窗族共用同一档阈值（global_popups.py 里声明的常量名）。
CODE_ALIASES = {
    "date_change_title": "_GAME_NOTICE_TITLE_THRESHOLD",
    "login_reward_title": "_GAME_NOTICE_TITLE_THRESHOLD",
    "knights_activity_title": "_GAME_NOTICE_TITLE_THRESHOLD",
    "uncontrollable_title": "_GAME_NOTICE_TITLE_THRESHOLD",
    "tutorial_unlock_title": "_GAME_NOTICE_TITLE_THRESHOLD",
    "relationship_unlock_title": "_GAME_NOTICE_TITLE_THRESHOLD",
    "relationship_unlock_ok": "_GAME_NOTICE_TITLE_THRESHOLD",
    "date_change_close": "_GAME_NOTICE_CLOSE_THRESHOLD",
    "login_reward_close": "_GAME_NOTICE_CLOSE_THRESHOLD",
    "knights_activity_close": "_GAME_NOTICE_CLOSE_THRESHOLD",
    "uncontrollable_close": "_GAME_NOTICE_CLOSE_THRESHOLD",
    "tutorial_skip_button": "_GAME_NOTICE_CLOSE_THRESHOLD",
    "tutorial_skip_confirm": "_GAME_NOTICE_CLOSE_THRESHOLD",
    "network_disconnected_message": "_NETWORK_THRESHOLD",
    "network_message": "_NETWORK_THRESHOLD",
    "network_reconnect_message": "_NETWORK_THRESHOLD",
    "network_retry_button": "_NETWORK_RETRY_BUTTON_THRESHOLD",
    "tutorial_highlight_icon": "_TUTORIAL_HIGHLIGHT_THRESHOLD",
    "gift_claim_title": "_GIFT_CLAIM_THRESHOLD",
    "gift_claim_close": "_GIFT_CLAIM_THRESHOLD",
}
# 直接写在调用点、没有模块级常量的阈值（抄自源码，附行号）。
INLINE_THRESHOLDS = {
    # global_popups.find_friend_request_cancel：标题和取消的阈值均为 0.82。
    "friend_request_title": (0.82, global_popups._FRIEND_REQUEST_TITLE_REGION),
}
# pc/ 根下、共享同名图不存在、只能按源码判定归属的几张（其余都能由共享图反查）。
ROUTE_FALLBACK = {
    "arena_vs_confirm": "arena",
    "rank_close_hint": "arena",
}


@dataclass(frozen=True)
class Anchor:
    """一个登记点。模板路径均为相对 ``TEMPLATES`` 的正斜杠路径。"""

    route: str
    name: str
    template: str
    shared: str
    overlay: str
    region: tuple[int, int, int, int]
    threshold: float | None
    mode: str
    purpose: str
    source: str
    note: str = ""

    @property
    def key(self) -> str:
        return f"{self.route}/{self.name}/{self.template}"

    @property
    def dedup_key(self) -> tuple[str, str, str]:
        return (self.name, self.shared, self.overlay)

    @property
    def loaded(self) -> str:
        """PC 上真正加载的那一版。"""
        return self.overlay or self.shared


@dataclass(frozen=True)
class AtomRef:
    route: str
    name: str
    atom: AtomEvidence
    purpose: str
    shared: str


def rel(path: Path) -> str:
    return path.resolve().relative_to(TEMPLATES.resolve()).as_posix()


def shared_of(overlay: Path) -> Path:
    """按 template_paths.py 的 pc/ 约定还原共享路径（两种目录布局都适用）。"""
    parts = [part for part in overlay.relative_to(TEMPLATES).parts if part != PC_SUBDIR]
    return TEMPLATES.joinpath(*parts)


def load_rgb(path: Path) -> np.ndarray | None:
    try:
        encoded = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    if not encoded.size:
        return None
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        return None
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


# ── 帧池与平台 ────────────────────────────────────────────────────────────────

def frame_inventory() -> tuple[list[Path], list[Path]]:
    """只读 PNG 头，按仓库相对路径排序；原图规格不符的完整画面单列。"""
    kept: list[Path] = []
    rejected: list[Path] = []
    for root in FRAME_ROOTS:
        for path in root.rglob("*.png"):
            if not path.is_file():
                continue
            try:
                with Image.open(path, formats=["PNG"]) as image:
                    width, height = image.size
            except (OSError, ValueError):
                continue
            if (width, height) == RENDER_SIZE:
                kept.append(path)
            elif (width, height) != PORTRAIT_SIZE and width >= RENDER_SIZE[0] and height >= RENDER_SIZE[1]:
                rejected.append(path)
    def order(path):
        return path.relative_to(ROOT).as_posix()
    return sorted(kept, key=order), sorted(rejected, key=order)


def frame_pool() -> list[Path]:
    return frame_inventory()[0]


def backend_of(path: Path) -> str:
    """只看显式路径标记，不猜平台。"""
    parts = path.relative_to(ROOT).parts
    name = path.name
    if any(part in {"desktop_worker", "pc_pages"} or part.endswith("_pc") for part in parts):
        return "pc"
    if PC_SUBDIR in parts or "_pc" in name:
        return "pc"
    return "emu"


# ── 锚点定义 ──────────────────────────────────────────────────────────────────

def _purpose(profile: EvidenceProfile, key: str) -> str:
    for page in profile.pages:
        refs = (*page.required, *page.forbidden, *(k for group in page.any_of for k in group))
        if key in refs:
            return "判页"
    if any(token in key for token in ("button", "close", "confirm", "cancel", "tab")):
        return "点击点"
    return "定位"


def _evidence_refs() -> list[AtomRef]:
    refs: list[AtomRef] = []
    for module in EVIDENCE_MODULES:
        route = module.__name__.split(".")[-1]
        builder = next(name for name in dir(module) if name.startswith("build_") and "evidence" in name)
        profile = getattr(module, builder)(TEMPLATES / route)
        for key, atom in profile.atoms.items():
            resolved = ""
            for candidate in (TEMPLATES / route / atom.template_path, TEMPLATES / atom.template_path):
                if candidate.is_file():
                    resolved = rel(candidate)
                    break
            refs.append(AtomRef(route, key, atom, _purpose(profile, key), resolved))
    return refs


def _navigation_refs() -> list[AtomRef]:
    regions = getattr(navigation.Epic7Navigator, "_REGIONS", {})
    default_threshold = getattr(navigation.Epic7Navigator._locate, "__defaults__", (0.82,))[0]
    arena_thresholds = getattr(navigation, "ARENA_THRESHOLDS", {})
    story_thresholds = getattr(navigation, "STORY_THRESHOLDS", {})
    white_anchors = getattr(navigation, "WHITE_MASK_ANCHORS", {})
    refs: list[AtomRef] = []
    for name, region in regions.items():
        if not isinstance(region, tuple) or len(region) != 4:
            continue
        filename = NAV_ALIASES.get(name, f"{name}.png")
        path = TEMPLATES / "navigation" / filename
        if not path.is_file():
            path = TEMPLATES / filename
        if not path.is_file():
            continue
        threshold = (arena_thresholds.get(name) or story_thresholds.get(name)
                     or default_threshold)
        if name in white_anchors:
            threshold = white_anchors[name]
        mode = matcher.MATCH_MODE_WHITE_MASK if name in white_anchors else matcher.MATCH_MODE_RAW
        atom = AtomEvidence(key=name, template_path=rel(path), region=region,
                            threshold=float(threshold), match_mode=mode)
        refs.append(AtomRef("navigation", name, atom, "判页", rel(path)))
    return refs


def _code_constants() -> list[tuple[str, float | tuple[int, int, int, int]]]:
    """只收模块级声明的阈值 / 区域常量，不从注释或分数里猜。"""
    found: list[tuple[str, float | tuple[int, int, int, int]]] = []
    for module in CODE_MODULES:
        for name, value in inspect.getmembers(module):
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and "THRESHOLD" in name:
                if 0.5 <= float(value) <= 1.0:
                    found.append((name, float(value)))
            elif isinstance(value, tuple) and len(value) == 4 and "REGION" in name:
                if all(isinstance(v, int) for v in value):
                    found.append((name, tuple(value)))
            elif isinstance(value, dict):
                for key, item in value.items():
                    if isinstance(key, str) and isinstance(item, (int, float)) and 0.5 <= float(item) <= 1.0:
                        found.append((key, float(item)))
    return found


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _lookup_constant(stem: str, kind: str, constants):
    if kind == "threshold" and stem in CODE_ALIASES:
        alias = CODE_ALIASES[stem]
        for name, value in constants:
            if name == alias and isinstance(value, float):
                return float(value)
    variants = [stem]
    for suffix in SUFFIXES:
        if stem.endswith(suffix) and len(stem) > len(suffix):
            variants.append(stem[: -len(suffix)])
    for variant in variants:
        needle = _normalise(variant)
        if not needle:
            continue
        matches = [(name, value) for name, value in constants
                   if (isinstance(value, float) if kind == "threshold" else isinstance(value, tuple))
                   and needle in _normalise(name)]
        if matches:
            shortest = min(matches, key=lambda pair: (len(pair[0]), pair[0]))
            return float(shortest[1]) if kind == "threshold" else tuple(shortest[1])
    return None


def build_anchors() -> list[Anchor]:
    """兼容素材与两个白名单中的锚点名 ⇒ 登记点（无遗漏、无重复）。"""
    return list(_build_anchors_cached())


@functools.lru_cache(maxsize=1)
def _build_anchors_cached() -> tuple[Anchor, ...]:
    refs = _evidence_refs() + _navigation_refs()
    by_shared: dict[str, AtomRef] = {}
    by_route_file: dict[tuple[str, str], AtomRef] = {}
    by_name: dict[str, AtomRef] = {}
    for ref in refs:
        if ref.shared:
            by_shared.setdefault(ref.shared, ref)
        by_route_file.setdefault((ref.route, Path(ref.atom.template_path).name), ref)
        by_name.setdefault(ref.name, ref)

    constants = _code_constants()
    anchors: dict[tuple[str, str, str], Anchor] = {}
    pc_images = sorted((path for path in TEMPLATES.rglob("*.png") if PC_SUBDIR in path.parts), key=rel)
    rel_of = {path: rel(path) for path in pc_images}
    shared_rel_of = {}
    for path in pc_images:
        shared_path = shared_of(path)
        shared_rel_of[path] = rel(shared_path) if shared_path.is_file() else ""

    for path in pc_images:
        shared_rel = shared_rel_of[path]
        ref = by_shared.get(shared_rel) if shared_rel else None
        if ref is None and shared_rel:
            ref = by_route_file.get((shared_rel.split("/")[0], path.name))
        if ref is None:
            candidates = [item for (_, filename), item in by_route_file.items() if filename == path.name]
            if len({item.shared for item in candidates}) == 1:
                ref = candidates[0]

        if ref is not None:
            route, name = ref.route, ref.name
            region, threshold, mode = ref.atom.region, ref.atom.threshold, ref.atom.match_mode
            purpose, source = ref.purpose, "evidence"
        else:
            parts = path.relative_to(TEMPLATES).parts
            route = parts[0] if len(parts) > 1 and parts[0] != PC_SUBDIR else ""
            if not route:
                route = ROUTE_FALLBACK.get(path.stem, "global")
            name = path.stem
            inline = INLINE_THRESHOLDS.get(name)
            threshold = inline[0] if inline else _lookup_constant(name, "threshold", constants)
            region = ((inline[1] if inline else None)
                      or _lookup_constant(name, "region", constants)
                      or (0, 0, RENDER_SIZE[0], RENDER_SIZE[1]))
            mode = matcher.MATCH_MODE_RAW
            purpose = "点击点" if any(t in name for t in ("button", "close", "confirm", "cancel", "tab")) else "定位"
            source = "code-constant"

        note = ""
        if shared_rel:
            twin = [rel_of[other] for other in pc_images
                    if other != path and shared_rel_of[other] == shared_rel]
            if twin:
                note = "双目录布局，与 " + "、".join(twin) + " 字节相同；各自登记"
        anchor = Anchor(route, name, rel_of[path], shared_rel, rel_of[path], tuple(region),
                        threshold, mode, purpose, source, note)
        anchors.setdefault(anchor.dedup_key, anchor)

    # 白名单：锚点名逐个必须出现在台账里；已被覆盖图行覆盖的不再重复登记。
    covered = {anchor.name for anchor in anchors.values()}
    whitelist = sorted(set(matcher.SMOOTH_FALLBACK_ANCHORS) | set(matcher.SCALE_FALLBACK_ANCHORS))
    for name in whitelist:
        if name in covered:
            continue
        ref = by_name.get(name)
        if ref is None:
            raise SystemExit(f"白名单锚点 {name!r} 在证据画像与导航层里都找不到模板")
        shared_path = TEMPLATES / ref.shared
        overlay_path = shared_path.parent / PC_SUBDIR / shared_path.name
        overlay_rel = rel(overlay_path) if overlay_path.is_file() else ""
        anchor = Anchor(ref.route, name, ref.shared, ref.shared, overlay_rel,
                        tuple(ref.atom.region), ref.atom.threshold, ref.atom.match_mode,
                        ref.purpose, "whitelist")
        anchors.setdefault(anchor.dedup_key, anchor)
        covered.add(name)

    return tuple(sorted(anchors.values(), key=lambda item: item.key))


# ── 量分（按帧分块并行；按块序拼回，与并行度无关） ────────────────────────────

def _match_chunk(args):
    """specs = [(模板绝对路径, region, template_scale, mode)]；返回分数与命中中心。"""
    specs, paths = args
    cv2.setNumThreads(1)
    scores = np.full((len(specs), len(paths)), -1.0, dtype=np.float32)
    centers = np.zeros((len(specs), len(paths), 2), dtype=np.int32)
    cache: dict[str, np.ndarray | None] = {}
    for frame_index, path_str in enumerate(paths):
        screen = load_rgb(Path(path_str))
        if screen is None:
            continue
        require_render_frame(screen)
        for spec_index, (template_path, region, scale, mode) in enumerate(specs):
            if template_path not in cache:
                cache[template_path] = load_rgb(Path(template_path))
            template = cache[template_path]
            if template is None:
                continue
            found = matcher.find_best_template(
                screen, template, region=region, reference_size=RENDER_SIZE,
                mode=mode, template_scale=scale,
            )
            if found is not None:
                scores[spec_index, frame_index] = found.score
                centers[spec_index, frame_index] = found.center
    return scores, centers


def _run(specs, frame_paths: list[Path], workers: int):
    if not specs or not frame_paths:
        return (np.full((len(specs), len(frame_paths)), -1.0, dtype=np.float32),
                np.zeros((len(specs), len(frame_paths), 2), dtype=np.int32))
    chunks = [frame_paths[i:i + CHUNK_SIZE] for i in range(0, len(frame_paths), CHUNK_SIZE)]
    tasks = [(specs, [str(path) for path in chunk]) for chunk in chunks]
    if workers <= 1 or len(chunks) == 1:
        blocks = [_match_chunk(task) for task in tasks]
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(chunks))) as pool:
            blocks = list(pool.map(_match_chunk, tasks))
    return (np.concatenate([block[0] for block in blocks], axis=1),
            np.concatenate([block[1] for block in blocks], axis=1))


def _scale_probe(task):
    """单个 C 类候选：只按原样口径扫 §3.3 C 的 13 档，取 S+ 最高的一档。"""
    template_path, region, frame_paths = task
    specs = [(template_path, region, scale, matcher.MATCH_MODE_RAW) for scale in SCALES]
    block, _ = _match_chunk((specs, frame_paths))
    best_scale, best_score = 1.0, -1.0
    for row, scale in enumerate(SCALES):
        value = float(block[row].max()) if block[row].size else -1.0
        if value > best_score:
            best_score, best_scale = value, scale
    return best_scale, best_score


def top_two_gap(screen, template, region, mode, scale=1.0) -> float:
    """同一帧同一表示的前两名分差；抑制半径沿用 find_all_templates 的 40px。"""
    search_template = template
    require_render_frame(screen)
    if scale != 1.0:
        width = max(1, round(search_template.shape[1] * scale))
        height = max(1, round(search_template.shape[0] * scale))
        interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
        search_template = cv2.resize(search_template, (width, height), interpolation=interpolation)
    offset_x, offset_y, width, height = region
    work = screen[offset_y:offset_y + height, offset_x:offset_x + width]
    if mode != matcher.MATCH_MODE_RAW:
        work = matcher._prepare(work, mode)
        search_template = matcher._prepare(search_template, mode)
    result = cv2.matchTemplate(work, search_template, cv2.TM_CCOEFF_NORMED)
    if mode != matcher.MATCH_MODE_RAW:
        np.nan_to_num(result, copy=False, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, first, _, location = cv2.minMaxLoc(result)
    column, row = location
    gap = NEGATIVE_GAP
    result[max(0, row - gap):row + gap, max(0, column - gap):column + gap] = -1.0
    _, second, _, _ = cv2.minMaxLoc(result)
    return float(first - second)


# ── 分类（严格按 §3.3 顺序；命中即停） ────────────────────────────────────────

def b_representation(item: "Metrics", limit: float) -> str | None:
    """B 类里既过 S+ 门槛又过 S- 门槛的表示；多个都满足时取 S+ 更高的那个。"""
    options: list[tuple[float, str]] = []
    for mode, positive, negative in (
        (matcher.MATCH_MODE_WHITE_MASK, item.white_positive, item.white_negative),
        (matcher.MATCH_MODE_SMOOTH, item.smooth_positive, item.smooth_negative),
    ):
        if positive >= limit + MARGIN_BC and negative < limit - EXCLUSIVE_BC:
            options.append((positive, mode))
    return max(options)[1] if options else None


@dataclass
class Metrics:
    threshold: float | None
    shared_exists: bool
    overlay_exists: bool
    has_pc_positive: bool
    pc_overlay: float
    pc_shared: float
    raw_positive: float
    white_positive: float
    smooth_positive: float
    raw_negative: float
    white_negative: float
    smooth_negative: float
    gap: float
    scale_positive: float = -1.0
    scale_negative: float = -1.0
    pc_positive_count: int = 0
    emu_positive_count: int = 0

    def decision(self, threshold: float | None = None) -> tuple[str, str]:
        """按 §3.3 判定；返回 (类别, 理由)。threshold 缺省用声明值。"""
        limit = self.threshold if threshold is None else threshold
        if not self.shared_exists:
            return "D", "无共享同名模板（只有 pc/ 文件）—— §3.3 第 1 条"
        if limit is None:
            return "X", "缺判据声明：业务代码里找不到该锚点的阈值常量"
        if not self.has_pc_positive:
            return "X", f"缺 PC 正例帧：{self.pc_note()}"
        if self.overlay_exists and self.pc_overlay < self.pc_shared - EXPIRED_E:
            return "E", (f"覆盖图过期：S+_pc(覆盖)={self.pc_overlay:.4f} < "
                         f"S+_pc(共享)={self.pc_shared:.4f} − {EXPIRED_E:.2f}")
        if (self.raw_positive >= limit + MARGIN_A
                and self.raw_negative < limit - EXCLUSIVE_A
                and self.gap >= GAP_A):
            return "A", "原样口径直接可用"
        b_mode = b_representation(self, limit)
        if b_mode is not None:
            positive = self.white_positive if b_mode == matcher.MATCH_MODE_WHITE_MASK else self.smooth_positive
            negative = self.white_negative if b_mode == matcher.MATCH_MODE_WHITE_MASK else self.smooth_negative
            return "B", f"{b_mode} 口径可用（S+={positive:.4f}，S-={negative:.4f}）"
        if (self.scale_positive >= limit + MARGIN_BC
                and self.scale_negative < limit - EXCLUSIVE_BC):
            return "C", "换尺度可用（原样口径下需扫尺寸）"
        return "X", (
            "A/B/C 门槛均未满足："
            f"raw S+={self.raw_positive:.4f} S-={self.raw_negative:.4f} g={self.gap:.4f}；"
            f"white_mask S+={self.white_positive:.4f} S-={self.white_negative:.4f}；"
            f"smooth S+={self.smooth_positive:.4f} S-={self.smooth_negative:.4f}；"
            + (f"scale S+={self.scale_positive:.4f} S-={self.scale_negative:.4f}"
               if self.scale_positive >= 0 else "scale 未达 S+ 门槛")
        )

    def pc_note(self) -> str:
        if self.pc_positive_count == 0 and self.emu_positive_count == 0:
            return "PC 与模拟器帧里都没有过阈帧（页面没进过现有帧，或现有帧里都低于阈值）"
        if self.pc_positive_count == 0:
            return "只有模拟器正例帧，PC 帧里没有过阈帧"
        return ""

    @property
    def category(self) -> str:
        return self.decision()[0]

    @property
    def reason(self) -> str:
        return self.decision()[1]


def _fmt(value: float) -> str:
    return "" if value < -0.5 else f"{value:.4f}"


def _fmt_frame(frame: Path, center, score: float) -> str:
    return f"{frame.relative_to(ROOT).as_posix()}@({center[0]},{center[1]})={score:.4f}"


def _winning(item: Metrics, category: str, anchor: Anchor) -> str:
    """判类所用的表示。D/E/X 用锚点声明口径，B 用真正过门槛的那个，C 用原样。"""
    if category == "B":
        mode = b_representation(item, item.threshold) if item.threshold is not None else None
        if mode is not None:
            return mode
        return (matcher.MATCH_MODE_WHITE_MASK
                if item.white_positive >= item.smooth_positive
                else matcher.MATCH_MODE_SMOOTH)
    if category == "C":
        return matcher.MATCH_MODE_RAW
    return anchor.mode


def _evidence_scores(item: Metrics, mode: str, category: str):
    """判类所用表示下的 (S+_pc, S-)。"""
    if category == "C":
        return item.scale_positive, item.scale_negative
    if mode == matcher.MATCH_MODE_WHITE_MASK:
        return item.white_positive, item.white_negative
    if mode == matcher.MATCH_MODE_SMOOTH:
        return item.smooth_positive, item.smooth_negative
    return item.raw_positive, item.raw_negative


# ── 主流程 ────────────────────────────────────────────────────────────────────

def _pre_category(item: Metrics) -> str | None:
    """§3.3 前三条（D / 阈值缺失 / 无 PC 正例 / E）：能定就直接给类别。"""
    if not item.shared_exists:
        return "D"
    if item.threshold is None:
        return "X"
    if not item.has_pc_positive:
        return "X"
    if item.overlay_exists and item.pc_overlay < item.pc_shared - EXPIRED_E:
        return "E"
    return None


def _probe_task(task):
    return _match_chunk(task)


def _probe(tasks, workers: int):
    """一批「锚点 × 自己的帧子集」小任务；任务数远多于把全部帧重新扫一遍。"""
    if not tasks:
        return []
    if workers <= 1:
        return [_probe_task(task) for task in tasks]
    with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
        return list(pool.map(_probe_task, tasks))


def _peak(values: np.ndarray, indices: list[int]) -> float:
    if not indices:
        return -1.0
    return max(float(values[i]) for i in indices)


def _argmax(values: np.ndarray, indices: list[int]) -> int:
    return max(indices, key=lambda i: (float(values[i]), -i))


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    args = list(sys.argv[1:] if argv is None else argv)
    workers = 8
    if "--workers" in args:
        workers = int(args[args.index("--workers") + 1])

    anchors = build_anchors()
    frames, rejected = frame_inventory()
    backends = [backend_of(path) for path in frames]
    pc_frames = [i for i, backend in enumerate(backends) if backend == "pc"]
    emu_frames = [i for i, backend in enumerate(backends) if backend == "emu"]
    frame_count = len(frames)

    # ── 第一轮：**只量声明口径**。§3.3 的正例集、E 类、A 类用的都是声明口径，
    # 白膜/低通只在「该锚点自己的 PC 正例帧」上补量（第二轮），不铺全库。
    specs: list[tuple[str, tuple, float, str]] = []
    index: dict[tuple[str, str], int] = {}
    for anchor in anchors:
        for version, template in (("shared", anchor.shared), ("overlay", anchor.overlay)):
            if not template:
                continue
            index[(anchor.key, version)] = len(specs)
            specs.append((str(TEMPLATES / template), anchor.region, 1.0, anchor.mode))
    print(f"帧池 {frame_count}；登记点 {len(anchors)}；第一轮 {len(specs)} 个规格（声明口径 × 全部帧）……",
          flush=True)
    scores1, centers1 = _run(specs, frames, workers)

    def declared(anchor: Anchor, version: str) -> np.ndarray:
        slot = index.get((anchor.key, version))
        return scores1[slot] if slot is not None else np.full(frame_count, -1.0, dtype=np.float32)

    def declared_centers(anchor: Anchor, version: str) -> np.ndarray:
        slot = index.get((anchor.key, version))
        return centers1[slot] if slot is not None else np.zeros((frame_count, 2), dtype=np.int32)

    full: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
    positives: dict[str, tuple[list[int], list[int]]] = {}
    pos: dict[str, dict[str, float]] = {}
    neg: dict[str, dict[str, float]] = {}
    metrics: dict[str, Metrics] = {}

    for anchor in anchors:
        version = "overlay" if anchor.overlay else "shared"
        shared = declared(anchor, "shared")
        overlay = declared(anchor, "overlay")
        primary = np.maximum(shared, overlay)
        loaded = overlay if anchor.overlay else shared
        full[(anchor.key, anchor.mode)] = (loaded, declared_centers(anchor, version))

        if anchor.threshold is None:
            pc_positive: list[int] = []
            emu_positive: list[int] = []
        else:
            pc_positive = [i for i in pc_frames if primary[i] >= anchor.threshold]
            emu_positive = [i for i in emu_frames if primary[i] >= anchor.threshold]
        positives[anchor.key] = (pc_positive, emu_positive)
        blocked = set(pc_positive) | set(emu_positive)
        negative = [i for i in range(frame_count) if i not in blocked]

        pos[anchor.key] = {mode: -1.0 for mode in MODES}
        neg[anchor.key] = {mode: -1.0 for mode in MODES}
        pos[anchor.key][anchor.mode] = _peak(loaded, pc_positive)
        neg[anchor.key][anchor.mode] = _peak(loaded, negative)

        metrics[anchor.key] = Metrics(
            threshold=anchor.threshold,
            shared_exists=bool(anchor.shared),
            overlay_exists=bool(anchor.overlay),
            has_pc_positive=bool(pc_positive),
            pc_overlay=_peak(overlay, pc_positive),
            pc_shared=_peak(shared, pc_positive),
            raw_positive=-1.0,
            white_positive=-1.0,
            smooth_positive=-1.0,
            raw_negative=-1.0,
            white_negative=-1.0,
            smooth_negative=-1.0,
            gap=0.0,
            pc_positive_count=len(pc_positive),
            emu_positive_count=len(emu_positive),
        )

    def sync(anchor: Anchor) -> Metrics:
        item = metrics[anchor.key]
        item.raw_positive = pos[anchor.key][matcher.MATCH_MODE_RAW]
        item.white_positive = pos[anchor.key][matcher.MATCH_MODE_WHITE_MASK]
        item.smooth_positive = pos[anchor.key][matcher.MATCH_MODE_SMOOTH]
        item.raw_negative = neg[anchor.key][matcher.MATCH_MODE_RAW]
        item.white_negative = neg[anchor.key][matcher.MATCH_MODE_WHITE_MASK]
        item.smooth_negative = neg[anchor.key][matcher.MATCH_MODE_SMOOTH]
        return item

    # ── 第二轮：白膜 / 低通只在各锚点自己的 PC 正例帧上补量（B 类的 S+ 只需要这些帧）
    tasks = []
    order = []
    for anchor in anchors:
        pc_positive, _ = positives[anchor.key]
        if not pc_positive:
            continue
        order.append(anchor)
        tasks.append((
            [(str(TEMPLATES / anchor.loaded), anchor.region, 1.0, matcher.MATCH_MODE_WHITE_MASK),
             (str(TEMPLATES / anchor.loaded), anchor.region, 1.0, matcher.MATCH_MODE_SMOOTH)],
            [str(frames[i]) for i in pc_positive],
        ))
    if order:
        print(f"第二轮：白膜/低通补量 {len(order)} 个锚点的 PC 正例帧……", flush=True)
        for anchor, (block, _) in zip(order, _probe(tasks, workers), strict=True):
            if block.shape[1]:
                pos[anchor.key][matcher.MATCH_MODE_WHITE_MASK] = float(block[0].max())
                pos[anchor.key][matcher.MATCH_MODE_SMOOTH] = float(block[1].max())

    # 声明口径不是原样的那几个锚点，A 类还需要一次原样全库量分（数量很少）。
    raw_extra = [anchor for anchor in anchors
                 if anchor.mode != matcher.MATCH_MODE_RAW and anchor.threshold is not None]
    if raw_extra:
        specs_raw = [(str(TEMPLATES / anchor.loaded), anchor.region, 1.0, matcher.MATCH_MODE_RAW)
                     for anchor in raw_extra]
        scores_raw, centers_raw = _run(specs_raw, frames, workers)
        for row, anchor in enumerate(raw_extra):
            pc_positive, emu_positive = positives[anchor.key]
            blocked = set(pc_positive) | set(emu_positive)
            negative = [i for i in range(frame_count) if i not in blocked]
            pos[anchor.key][matcher.MATCH_MODE_RAW] = _peak(scores_raw[row], pc_positive)
            neg[anchor.key][matcher.MATCH_MODE_RAW] = _peak(scores_raw[row], negative)
            full[(anchor.key, matcher.MATCH_MODE_RAW)] = (scores_raw[row], centers_raw[row])

    for anchor in anchors:
        sync(anchor)

    gap_cache: dict[tuple[str, str], float] = {}

    def gap_of(anchor: Anchor, mode: str) -> float:
        cache_key = (anchor.key, mode)
        if cache_key in gap_cache:
            return gap_cache[cache_key]
        value = 0.0
        data = full.get((anchor.key, mode))
        pc_positive, _ = positives[anchor.key]
        if data is not None and pc_positive:
            values = data[0]
            best = _argmax(values, pc_positive)
            screen = load_rgb(frames[best])
            template = load_rgb(TEMPLATES / anchor.loaded)
            if screen is not None and template is not None:
                value = top_two_gap(screen, template, anchor.region, mode, 1.0)
        gap_cache[cache_key] = value
        return value

    # ── 第三轮：A 类候选只差一个「前两名分差」
    for anchor in anchors:
        item = metrics[anchor.key]
        if _pre_category(item) is not None:
            continue
        threshold = item.threshold
        if (item.raw_positive >= threshold + MARGIN_A
                and item.raw_negative < threshold - EXCLUSIVE_A):
            item.gap = gap_of(anchor, matcher.MATCH_MODE_RAW)

    # ── 第四轮：B 类候选（A 没过、白膜/低通的 S+ 过线）才做一次全库 S- 量分
    b_candidates = [anchor for anchor in anchors
                    if _pre_category(metrics[anchor.key]) is None
                    and metrics[anchor.key].category != "A"
                    and metrics[anchor.key].threshold is not None
                    and max(metrics[anchor.key].white_positive,
                            metrics[anchor.key].smooth_positive)
                    >= metrics[anchor.key].threshold + MARGIN_BC]
    if b_candidates:
        print(f"第四轮：B 类候选 {len(b_candidates)} 个做全库负例量分……", flush=True)

        def negatives_of(anchor: Anchor) -> list[int]:
            pc_positive, emu_positive = positives[anchor.key]
            blocked = set(pc_positive) | set(emu_positive)
            return [i for i in range(frame_count) if i not in blocked]

        # 先只量「S+ 更高的那个表示」。B 的判据是「存在一个表示同时过 S+/S-」，
        # 大多数候选第一个就过；只有没过的那批才补量另一个表示 —— 省掉一半全库量分。
        def fill(anchors_batch, modes_batch) -> list[Anchor]:
            specs_b = [(str(TEMPLATES / anchor.loaded), anchor.region, 1.0, mode)
                       for anchor, mode in zip(anchors_batch, modes_batch, strict=True)]
            scores_b, centers_b = _run(specs_b, frames, workers)
            failed = []
            for row, (anchor, mode) in enumerate(zip(anchors_batch, modes_batch, strict=True)):
                negative = negatives_of(anchor)
                neg[anchor.key][mode] = _peak(scores_b[row], negative)
                full[(anchor.key, mode)] = (scores_b[row], centers_b[row])
                sync(anchor)
                if metrics[anchor.key].category != "B":
                    failed.append(anchor)
            return failed

        first_mode = {
            anchor.key: (matcher.MATCH_MODE_WHITE_MASK
                         if metrics[anchor.key].white_positive >= metrics[anchor.key].smooth_positive
                         else matcher.MATCH_MODE_SMOOTH)
            for anchor in b_candidates
        }
        retry = fill(b_candidates, [first_mode[anchor.key] for anchor in b_candidates])
        if retry:
            print(f"第四轮：{len(retry)} 个候选第一个表示没排他，补量另一个……", flush=True)
            fill(retry, [matcher.MATCH_MODE_SMOOTH if first_mode[anchor.key] == matcher.MATCH_MODE_WHITE_MASK
                         else matcher.MATCH_MODE_WHITE_MASK for anchor in retry])

    # ── 第五轮：剩下的 C 类候选扫尺度，再在全库负例上量 S-
    scale_choice: dict[str, float] = {}
    c_candidates = [anchor for anchor in anchors
                    if _pre_category(metrics[anchor.key]) is None
                    and metrics[anchor.key].category == "X"]
    if c_candidates:
        print(f"第五轮：C 类候选 {len(c_candidates)} 个扫尺度……", flush=True)
        tasks = [(str(TEMPLATES / anchor.loaded), anchor.region,
                  [str(frames[i]) for i in positives[anchor.key][0]])
                 for anchor in c_candidates]
        for anchor, (best_scale, best_score) in zip(c_candidates, _probe_scales(tasks, workers), strict=True):
            scale_choice[anchor.key] = best_scale
            metrics[anchor.key].scale_positive = best_score

        heavy = [anchor for anchor in c_candidates
                 if scale_choice[anchor.key] != 1.0
                 and metrics[anchor.key].scale_positive
                 >= (anchor.threshold or 1.0) + MARGIN_BC]
        if heavy:
            print(f"第五轮：{len(heavy)} 个候选按最佳尺度做全库负例量分……", flush=True)
            specs_c = [(str(TEMPLATES / anchor.loaded), anchor.region,
                        scale_choice[anchor.key], matcher.MATCH_MODE_RAW) for anchor in heavy]
            scores_c, centers_c = _run(specs_c, frames, workers)
            for row, anchor in enumerate(heavy):
                pc_positive, emu_positive = positives[anchor.key]
                blocked = set(pc_positive) | set(emu_positive)
                negative = [i for i in range(frame_count) if i not in blocked]
                metrics[anchor.key].scale_negative = _peak(scores_c[row], negative)
                full[(anchor.key, matcher.MATCH_MODE_RAW)] = (scores_c[row], centers_c[row])

    # ── 收尾：非 A 行的 g 也按判类所用表示量一次，保证 g 列与「表示」列自洽
    for anchor in anchors:
        item = metrics[anchor.key]
        if not item.has_pc_positive:
            continue
        mode = _winning(item, item.category, anchor)
        if (anchor.key, mode) not in gap_cache:
            item.gap = gap_of(anchor, mode)

    rows, manifest = _build_rows(anchors, metrics, positives, frames, scale_choice, full)

    for out_dir in OUT_DIRS:
        out_dir.mkdir(parents=True, exist_ok=True)
        with (out_dir / "anchor_ledger.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        (out_dir / "anchor_ledger_negatives.txt").write_text(manifest, encoding="utf-8")
    summary = _summary(rows, anchors, metrics, frames, pc_frames, emu_frames, scale_choice)
    if rejected:
        summary += "\n## 未验收的非原图尺寸完整画面\n\n" + "\n".join(
            "- " + path.relative_to(ROOT).as_posix() for path in rejected
        ) + "\n"
    for out_dir in OUT_DIRS:
        (out_dir / "anchor_ledger_summary.md").write_text(summary, encoding="utf-8")

    counts = {key: 0 for key in "ABCDEX"}
    for row in rows:
        counts[str(row["类别"])] = counts.get(str(row["类别"]), 0) + 1
    elapsed = time.perf_counter() - started
    print(f"帧池 {frame_count}（PC {len(pc_frames)} / 模拟器 {len(emu_frames)}）；"
          f"登记点 {len(rows)}；耗时 {elapsed:.1f}s")
    print("分类分布 " + " ".join(f"{key}={counts[key]}" for key in "ABCDEX"))
    return 2 if rejected else 0


def _probe_scales(tasks, workers: int):
    """C 类候选：只扫 §3.3 的 13 档，返回每锚点的 (最佳尺度, S+)。"""
    if workers <= 1:
        return [_scale_probe(task) for task in tasks]
    with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
        return list(pool.map(_scale_probe, tasks))


def _build_rows(anchors, metrics, positives, frames, scale_choice, full):
    rows: list[dict[str, object]] = []
    manifest = [
        "# P0 锚点台账负例集（冻结）。负例 = 帧池 − 该锚点正例，只允许增加、不允许删减。",
        "# 复现命令（工作目录 D:\\AI\\codex\\auto_game）：",
        "#   .venv\\Scripts\\python.exe -m auto_game_unified.tools.report_anchor_ledger",
        f"# 帧池 {len(frames)} 帧，索引从 0 开始；正例/负例都用这个索引指代。",
    ]
    for i, frame in enumerate(frames):
        manifest.append(f"{i}\t{frame.relative_to(ROOT).as_posix()}")
    manifest.append("#")
    manifest.append("# 逐锚点正例索引（其余帧即该锚点负例）：")
    manifest.append("# 锚点键\t正例数\tPC 正例索引\t模拟器正例索引")

    for anchor in anchors:
        item = metrics[anchor.key]
        category = item.category
        mode = _winning(item, category, anchor)
        positive_score, negative_score = _evidence_scores(item, mode, category)
        pc_positive, emu_positive = positives[anchor.key]
        scale = scale_choice.get(anchor.key, 1.0) if category == "C" else 1.0
        data = full.get((anchor.key, mode))

        hits = []
        emu_score = -1.0
        if data is not None:
            values, positions = data
            if pc_positive:
                ordered = sorted(pc_positive, key=lambda i: (-float(values[i]), i))
                for i in ordered[:3]:
                    hits.append(_fmt_frame(frames[i], positions[i], float(values[i])))
            if emu_positive:
                emu_score = max(float(values[i]) for i in emu_positive)
                best_emu = max(emu_positive, key=lambda i: (float(values[i]), -i))
                hits.append("emu:" + _fmt_frame(frames[best_emu], positions[best_emu],
                                                float(values[best_emu])))

        threshold = anchor.threshold
        margin = "" if threshold is None or positive_score < -0.5 else f"{positive_score - threshold:.4f}"
        exclusive = "" if threshold is None or negative_score < -0.5 else f"{threshold - negative_score:.4f}"
        notes = [f"来源={anchor.source}"]
        notes.append(f"正例PC={len(pc_positive)};正例EMU={len(emu_positive)}")
        notes.append(f"负例={len(frames) - len(pc_positive) - len(emu_positive)}")
        notes.append(f"判定={item.reason}")
        if anchor.note:
            notes.append(anchor.note)

        rows.append({
            "路线": anchor.route,
            "锚点": anchor.name,
            "模板": anchor.template,
            "共享版": anchor.shared,
            "覆盖版": anchor.overlay,
            "用途": anchor.purpose,
            "阈值": "" if threshold is None else f"{threshold:.2f}",
            "S+_pc": _fmt(positive_score),
            "S+_emu": _fmt(emu_score),
            "S-": _fmt(negative_score),
            "m": margin,
            "e": exclusive,
            "g": _fmt(item.gap),
            "表示": mode,
            "尺度": f"{scale:.2f}",
            "类别": category,
            "正例帧": ";".join(hits),
            "备注": ";".join(notes),
        })
        manifest.append(
            f"{anchor.key}\t{len(pc_positive) + len(emu_positive)}\t"
            + ",".join(str(i) for i in pc_positive)
            + "\t" + ",".join(str(i) for i in emu_positive)
        )
    return rows, "\n".join(manifest) + "\n"


def _summary(rows, anchors, metrics, frames, pc_frames, emu_frames, scale_choice) -> str:
    counts = {key: 0 for key in "ABCDEX"}
    for row in rows:
        counts[str(row["类别"])] = counts.get(str(row["类别"]), 0) + 1
    lines = [
        "# P0 锚点台账汇总",
        "",
        "## 冻结常量（§3.3）",
        "",
        "| 常量 | 值 | 用途 |",
        "|---|---|---|",
        f"| MARGIN_A | {MARGIN_A:.2f} | A 类 S+ 余量 |",
        f"| EXCLUSIVE_A | {EXCLUSIVE_A:.2f} | A 类排他余量 |",
        f"| GAP_A | {GAP_A:.2f} | A 类前两名分差 |",
        f"| MARGIN_BC | {MARGIN_BC:.2f} | B/C 类 S+ 余量 |",
        f"| EXCLUSIVE_BC | {EXCLUSIVE_BC:.2f} | B/C 类排他余量 |",
        f"| EXPIRED_E | {EXPIRED_E:.2f} | E 类覆盖图过期差 |",
        "| 尺度范围 | 0.94~1.06 步长 0.01 | C 类扫尺寸档位 |",
        f"| 帧池 | {len(frames)} 帧（PC {len(pc_frames)} / 模拟器 {len(emu_frames)}） | 1920×1080 原图 |",
        "",
        "## 总数与分布",
        "",
        f"- 登记点总数：**{len(rows)}**（含 pc/ 覆盖图 {sum(1 for a in anchors if a.overlay)} 行、",
        f"  白名单单列 {sum(1 for a in anchors if a.source == 'whitelist')} 行）。",
        "- 分布：" + " / ".join(f"{key}={counts[key]}" for key in "ABCDEX"),
        "- 负例集：`anchor_ledger_negatives.txt` 已冻结（帧池索引表 + 逐锚点正例索引，负例 = 帧池 − 正例）。",
        "",
        "## X 类逐条说明（缺哪类帧）",
        "",
    ]
    x_rows = [row for row in rows if row["类别"] == "X"]
    if not x_rows:
        lines.append("无。")
    for row in x_rows:
        name = row["锚点"]
        route = row["路线"]
        reason = str(row["备注"]).split("判定=")[-1].split(";")[0]
        lines.append(f"- `{name}`（{route}）：{reason}")
    lines += ["", "## 敏感性：阈值 ±0.02 时的类别变化", ""]
    changed = {"-0.02": [], "+0.02": []}
    for anchor in anchors:
        item = metrics[anchor.key]
        if item.threshold is None:
            continue
        base = item.category
        for label, delta in (("-0.02", -SENSITIVITY), ("+0.02", SENSITIVITY)):
            other = item.decision(round(item.threshold + delta, 2))[0]
            if other != base:
                changed[label].append(f"{anchor.name}({base}->{other})")
    for label, items in changed.items():
        tail = "" if not items else "（" + "、".join(items[:12]) + ("…" if len(items) > 12 else "") + "）"
        lines.append(f"- 阈值 {label}：**{len(items)}** 条类别变化{tail}")
    lines += ["", "## 固定种子抽检 20 条（锚点名 + S+ + 命中坐标）", "",
              f"种子 {SAMPLE_SEED}，对 (路线, 锚点, 模板) 排序后的台账做 `random.sample`，每次运行结果相同。", ""]
    sample = random.Random(SAMPLE_SEED).sample(
        sorted(rows, key=lambda row: (str(row["路线"]), str(row["锚点"]), str(row["模板"]))),
        min(SAMPLE_SIZE, len(rows)),
    )
    for index, row in enumerate(sample, 1):
        name = row["锚点"]
        route = row["路线"]
        category = row["类别"]
        hit = str(row["正例帧"]).split(";")[0] if row["正例帧"] else "无正例帧"
        score_pc = row["S+_pc"] or "—"
        score_neg = row["S-"] or "—"
        lines.append(f"{index}. `{name}`（{route}，{category}）：S+_pc={score_pc}，S-={score_neg}，命中 {hit}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
