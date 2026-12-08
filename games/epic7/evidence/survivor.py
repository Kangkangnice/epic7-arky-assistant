"""Visual evidence for the activity mini-game survivor route."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from auto_game_unified.core.matcher import Match, find_best_template, load_template
from auto_game_unified.core.visual_evidence import VisualKind

from .common import AtomEvidence, EvidenceProfile, EvidenceState, PageEvidence


REFERENCE_SIZE = (1982, 1132)
# 开局只发一把随机武器，武器名、图标、Lv 和描述文字每次都可能不同，都不能做锚点。
# 稳定的是卡片左上角的分类标签：一个 22x23 的分类图标加「攻击武器」四个字。
# 首卡正例1.0000；story/reward、arena/result、expedition/result、lobby 反例最高0.4530。
WEAPON_CARD_THRESHOLD = 0.90
# 卡片在基准画面中的范围，实测自饱和度连通块 (757,282)-(1133,896)。卡片任意位置
# 都可点击，所以点击点直接用锚点命中中心；该中心必须落在卡片内，否则会点到卡片外。
WEAPON_CARD_BOX = (757, 282, 376, 614)

# 结算页只用固定标题，奖励数量、时间、武器名均可变；正1.0000，8反例最高0.3847。
RESULT_TITLE_THRESHOLD = 0.90
# 「重新进行」是循环的闭环动作：点一下直接进下一轮。实测正向 1.0000，负例最高 0.5077，取 0.90。
RESULT_RESTART_THRESHOLD = 0.90
# 按钮底板实测自饱和度连通块 (632,974)-(946,1067)。锚点命中中心 (789,1021) 落在这块内。
RESULT_RESTART_BOX = (632, 974, 314, 93)
# 右边并排的「确认」底板 (978,973)-(1293,1067)：尺寸与「重新进行」只差 1 像素、中心只差
# 346 像素。误点它会离开结算流程，所以「重新进行」的搜索区域必须收紧到左半边。
CONFIRM_BUTTON_BOX = (978, 973, 315, 94)

# 局内固定 Score 标签排除可变分值、计时；正1.0000、反最高0.5228。
BATTLE_SCORE_THRESHOLD = 0.90

# 升级弹窗使用标题或重新抽取文字（any_of）；两项均须紧裁字形。
# 半透明标题背景可改变亮度（R均值169/101），紧裁后正0.9171、反最高0.3310；
# 重抽按钮正0.9874、反最高0.1867，灰态可能需标题补足。
# 副标题请选择武器对变化背景不稳（现场0.7101），不作为锚点。
LEVEL_UP_THRESHOLD = 0.90
# 三张卡横向并排、位置固定（无滚动），格式 (x, y, width, height)，实测自饱和度连通块。
LEVEL_UP_CARDS = (
    (326, 239, 380, 662),
    (759, 276, 374, 616),
    (1183, 282, 376, 614),
)
# 卡片顶部标签栏（分类图标 + 分类名）所在的纵向范围。卡面颜色就体现在这一条上，
# 是判断「哪张是蓝卡」的取样带。
LEVEL_UP_LABEL_STRIP_Y = (310, 380)
# 升级页底部中央的「重新抽取」按钮实测盒 (980,1037)-(1100,1072)，旁边标着剩余次数。
# 它会消耗抽取次数，**永远不许点**（同结算页的「确认」）；它的文字同时是升级页的
# 判别锚点——锚点中心必须落在这个盒子里，这条由测试守住。
LEVEL_UP_REDRAW_BOX = (980, 1037, 120, 35)
# 蓝卡（= 攻击武器，含开局那把）标签栏中位色相实测：开局卡 94、升级页左卡 94、右卡 94。
# 青绿卡（辅助武器）实测 76~77。下界取两者中点（86）留安全间隔；上界放宽到蓝紫交界，
# 避免更深的蓝卡被误判成非蓝。
BLUE_CARD_HUE = (86, 128)

REGIONS = {
    # 收紧到卡片头部一带：既覆盖锚点，又把局内动态画面和底部区域排除在搜索范围外。
    "weapon_card_label": (700, 250, 480, 170),
    # 标题一带。窗口要容得下 220x66 的模板滑动，再往外留点余量防轻微偏移。
    "result_title": (790, 120, 380, 170),
    # 左半边按钮区：右边界 900 小于「确认」底板起点 978，孪生按钮进不了搜索范围。
    "result_restart": (700, 970, 200, 110),
    # 标题一条，收紧到文字所在行，避免在别处文字上误命中。
    "level_up_title": (860, 60, 200, 130),
    # 「重新抽取」一带。模板 132x47，这个窗口够它滑动，又不会滑到别的按钮上。
    "level_up_redraw": (950, 1005, 180, 100),
    # 右上角分值一带。避开底部中央的「重新抽取」按钮（(980,1037)-(1100,1072)）与
    # 雷电键位提示浮层（约 (1668,617)），这两个都不是游戏 UI。
    "battle_score_label": (1380, 60, 260, 150),
}

THRESHOLDS = {
    "weapon_card_label": WEAPON_CARD_THRESHOLD,
    "result_title": RESULT_TITLE_THRESHOLD,
    "result_restart": RESULT_RESTART_THRESHOLD,
    "level_up_title": LEVEL_UP_THRESHOLD,
    "level_up_redraw": LEVEL_UP_THRESHOLD,
    "battle_score_label": BATTLE_SCORE_THRESHOLD,
}


_VISUAL_KINDS = {
    "weapon_card_label": VisualKind.COMPOSITE,
    "result_title": VisualKind.TEXT,
    "result_restart": VisualKind.TEXT,
    "level_up_title": VisualKind.TEXT,
    "level_up_redraw": VisualKind.TEXT,
    "battle_score_label": VisualKind.TEXT,
}

# 结算、重开、升级、重抽及战绩文字可使用 PC 公共文字兜底。
_TEXT_FALLBACK_ATOMS = frozenset({
    "result_title",
    "result_restart",
    "level_up_title",
    "level_up_redraw",
    "battle_score_label",
})


def build_survivor_evidence(template_root: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=f"survivor/{key}.png",
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key in REGIONS
    }
    return EvidenceProfile(
        atoms=atoms,
        # 顺序就是一轮循环的顺序：选首卡 -> 局内 -> （升级三选一）-> 结算 -> 回首卡页。
        pages=(
            PageEvidence(
                "survivor.weapon_card",
                required=("weapon_card_label",),
                # 升级左卡同样可命中攻击武器0.9994；排除重抽控件以区分首卡。
                forbidden=("level_up_redraw",),
            ),
            PageEvidence(
                "survivor.battle",
                required=("battle_score_label",),
            ),
            PageEvidence(
                "survivor.level_up",
                # 两个锚点任一命中即可：标题怕半透明面板透底，按钮怕抽完次数后变灰，
                # 谁先失效另一个都能兜住（见上面 LEVEL_UP_THRESHOLD 那段的实测数据）。
                any_of=(("level_up_title", "level_up_redraw"),),
            ),
            PageEvidence(
                "survivor.result",
                required=("result_title",),
            ),
        ),
        config_path=str(Path(__file__).resolve()),
        template_root=template_root,
    )


# 页面 -> 可点锚点。可点锚点为 None 表示这一页的点击目标不靠锚点算：
# 升级页的三张卡位置固定，由 `survivor.choose_level_up_card` 决定点哪张。
#
# 这个元组只管**判定顺序**和点哪儿；每一页的必要/排除锚点一律从 profile 里读，
# 免得 required / forbidden 在两处各写一份、改一处忘一处。
#
# **局内页排最后**：它的锚点是右上角的常驻 HUD 文字，弹窗盖上来时可能仍然可见，
# 所以必须先判弹窗页（结算 / 三选一），判不出来才认作「还在局内」。
# 四个页面的互斥性由 tests/test_survivor_evidence.py 的矩阵测试守着。
_PAGE_ORDER = (
    ("survivor.result", "result_restart"),
    ("survivor.level_up", None),
    ("survivor.weapon_card", "weapon_card_label"),
    ("survivor.battle", None),
)


@dataclass(frozen=True)
class SurvivorObservation:
    """一帧画面的识别结果。"""

    page: str | None
    anchor: tuple[int, int] | None


class SurvivorObserver:
    """运行时页面识别：按 evidence profile 做模板匹配，返回命中的页面与可点锚点中心。"""

    def __init__(self, profile: EvidenceProfile, template_root: Path) -> None:
        self.profile = profile
        self.template_root = template_root
        self.templates = {
            key: load_template(str(template_root / atom.template_path))
            for key, atom in profile.atoms.items()
        }

    def locate(self, screen: np.ndarray, key: str) -> Match | None:
        atom = self.profile.atom(key)
        match = find_best_template(
            screen,
            self.templates[key],
            region=atom.region,
            reference_size=atom.reference_size,
        )
        if match is None or match.score < atom.threshold:
            return None
        return match

    def observe(self, screen: np.ndarray) -> SurvivorObservation:
        # 先把每个锚点都定位一次，再把布尔结果交给 `PageEvidence.evaluate` 判页：
        # required / any_of / forbidden 的语义只在 `common.py` 里有一份实现，
        # 这里不再抄一遍（2026-09-16 加了 any_of 之后，抄的那份漏判会让每帧都命中升级页）。
        matches = {key: self.locate(screen, key) for key in self.profile.atoms}
        flags = {key: match is not None for key, match in matches.items()}
        for page_key, click_key in _PAGE_ORDER:
            page = self.profile.page(page_key)
            if page.evaluate(flags) is not EvidenceState.SAFE:
                continue
            if click_key is None:
                return SurvivorObservation(page_key, None)
            anchor = matches[click_key]
            return SurvivorObservation(
                page_key, None if anchor is None else anchor.center
            )
        return SurvivorObservation(None, None)


def build_survivor_observer(template_root: Path) -> SurvivorObserver:
    return SurvivorObserver(build_survivor_evidence(template_root), template_root)
