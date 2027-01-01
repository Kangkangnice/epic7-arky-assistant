"""Shared visual evidence models and profile validation."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Mapping

from .matcher import MATCH_MODE_RAW, MATCH_MODES


class EvidenceState(Enum):
    SAFE = "SAFE"
    UNSAFE = "UNSAFE"
    UNKNOWN = "UNKNOWN"


class VisualKind(Enum):
    """The visible evidence that identifies a control."""
    NATIVE = "native"
    TEXT = "text"
    ICON = "icon"
    WHITE_GLYPH = "white_glyph"
    NUMERIC = "numeric"
    STATE = "state"
    COMPOSITE = "composite"


class EvidenceTruth(Enum):
    """Observation status; missing/ambiguous evidence is not a negative."""
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class AtomEvidence:
    key: str
    template_path: str
    region: tuple[int, int, int, int]
    threshold: float
    description: str = ""
    required: bool = True
    reference_size: tuple[int, int] = (1920, 1080)
    # 同一控件已登记的其他外观，共用模板根。只有声明了候选的控件参与多图匹配。
    alt_template_paths: tuple[str, ...] = ()
    # 首选比对方式与素材类别分别声明。原图、白字掩膜和平滑的分数不可直接比较，
    # 更换首选方式时须用正反例复核阈值。已登记的补偿候选仍按原阈值验收。
    match_mode: str = MATCH_MODE_RAW
    # Repeated rows establish presence, not a unique click target. Actual row
    # selection must use the route's ordered multi-target contract.
    cardinality: str = "single"
    # NATIVE is retained for low-level probes without a registered control.
    visual_kind: VisualKind = VisualKind.NATIVE
    # 文字补偿由声明和运行环境共同决定，不能仅凭 visual_kind 开启。
    text_fallback: bool = False
    # A route observation can request the strict unique-candidate reader.
    strict_native: bool = False
    # 标题类锚点声明的**文字语义**。非空时，该锚点的定位在既有口径失败后追加
    # ``games.epic7.shared_text.confirm_text_template``（低通 + 多尺度 + 限区精确
    # 文字佐证 + 位置一致性检查），阈值仍用该锚点自己的 ``threshold``。
    #
    # ⚠️ 这是**内容声明**，不是兜底名单：它不携带分数、阈值、平台或后端信息，
    # 也不会让别的锚点继承。默认空 ⇒ 绝大多数锚点的行为与从前逐字节一致。
    # 可用于页面标题，也可为已核对前景页面和启用态的按钮提供文字佐证。
    title_literal: str = ""
    # 纯文字锚点可直接按限区 OCR 读字，不依赖模板像素；默认空 ⇒ 绝大多数锚点不变。
    # 与 title_literal 的区别：title_literal 是模板口径失败后的文字佐证，本字段是唯一读法。
    ocr_literal: str = ""


@dataclass(frozen=True)
class AtomObservation:
    key: str
    template: str
    config: str
    region: tuple[int, int, int, int]
    reference_size: tuple[int, int]
    threshold: float
    observed: bool
    score: float | None
    center: tuple[int, int] | None
    # 命中所用的模板缩放比例（1.0 = 原尺寸；见 `core.matcher.SCALE_FALLBACK_ANCHORS`）。
    # ⚠️ 必须记进诊断包：只报 ``score`` 的话，「0.94 分」到底是「画面变了」
    # 还是「换了一把尺子」事后完全分不出来 —— 而这两种情况要做的处置恰好相反。
    scale: float | None = None


@dataclass(frozen=True)
class PageEvidence:
    key: str
    required: tuple[str, ...] = ()
    any_of: tuple[tuple[str, ...], ...] = ()
    forbidden: tuple[str, ...] = ()

    def evaluate(self, observations: Mapping[str, bool]) -> EvidenceState:
        if any(observations.get(key, False) for key in self.forbidden):
            return EvidenceState.UNSAFE
        if not all(observations.get(key, False) for key in self.required):
            return EvidenceState.UNKNOWN
        if not all(
            any(observations.get(key, False) for key in group)
            for group in self.any_of
        ):
            return EvidenceState.UNKNOWN
        return EvidenceState.SAFE


    def evaluate_strict(self, observations: Mapping[str, EvidenceTruth]) -> EvidenceState:
        """Only independently observed absence can exclude a forbidden overlay.

        This evaluates a page contract, not permission for an action. Legacy
        bool-based consumers remain unchanged until their migration is verified.
        """
        def truth(key: str) -> EvidenceTruth:
            return observations.get(key, EvidenceTruth.UNKNOWN)

        if any(truth(key) is EvidenceTruth.PRESENT for key in self.forbidden):
            return EvidenceState.UNSAFE
        if any(truth(key) is not EvidenceTruth.ABSENT for key in self.forbidden):
            return EvidenceState.UNKNOWN
        if any(truth(key) is not EvidenceTruth.PRESENT for key in self.required):
            return EvidenceState.UNKNOWN
        if any(
            not any(truth(key) is EvidenceTruth.PRESENT for key in group)
            for group in self.any_of
        ):
            return EvidenceState.UNKNOWN
        return EvidenceState.SAFE


@dataclass(frozen=True)
class EvidenceProfile:
    atoms: Mapping[str, AtomEvidence]
    pages: tuple[PageEvidence, ...] = ()
    page_evaluator: Callable[
        [Mapping[str, AtomObservation]], Mapping[str, EvidenceState]
    ] | None = None
    config_path: str = ""
    template_root: Path | None = None
    # Explicitly migrated consumers share strict native observation with diagnostics.
    strict_native: bool = False

    def atom(self, key: str) -> AtomEvidence:
        return self.atoms[key]

    def page(self, key: str) -> PageEvidence:
        for page in self.pages:
            if page.key == key:
                return page
        raise KeyError(key)

    def page_atom_keys(self) -> tuple[str, ...]:
        """Atoms that can affect a page decision, in original declaration order."""
        if self.page_evaluator is not None:
            return tuple(self.atoms)
        used: set[str] = set()
        for page in self.pages:
            used.update(page.required)
            used.update(page.forbidden)
            for group in page.any_of:
                used.update(group)
        return tuple(key for key in self.atoms if key in used)

    def evaluate_pages(
        self, observations: Mapping[str, AtomObservation]
    ) -> dict[str, EvidenceState]:
        if self.page_evaluator is not None:
            return dict(self.page_evaluator(observations))
        flags = {key: item.observed for key, item in observations.items()}
        return {page.key: page.evaluate(flags) for page in self.pages}


def validate_profile(profile: EvidenceProfile, root: Path) -> list[str]:
    errors: list[str] = []
    atom_keys = set(profile.atoms)
    if profile.strict_native and profile.page_evaluator is not None:
        errors.append("Strict native profile requires declarative page contracts")

    for key, atom in profile.atoms.items():
        path = root / atom.template_path
        if atom.required and not path.is_file():
            errors.append(f"{key}: 模板不存在: {path}")
        # 必需候选模板与主模板同样检查存在性，防止判据静默降级。
        for alt in atom.alt_template_paths:
            alt_path = root / alt
            if atom.required and not alt_path.is_file():
                errors.append(f"{key}: 候选模板不存在: {alt_path}")
        if not 0.0 <= atom.threshold <= 1.0:
            errors.append(f"{key}: 阈值必须在 0 到 1 之间: {atom.threshold}")
        # 未知口径同样**出声**：写错一个字就退回原样比的话，阈值还是新口径的
        # 数字，判据会静默变成永假 —— 正是「判据不许静默降级」要拦的那一类。
        if not isinstance(atom.visual_kind, VisualKind):
            errors.append(f"{key}: 未知视觉类别: {atom.visual_kind}")
        if atom.cardinality not in ("single", "repeated"):
            errors.append(f"{key}: 未知的候选数量契约: {atom.cardinality}")
        if atom.match_mode not in MATCH_MODES:
            errors.append(
                f"{key}: 未知的匹配口径: {atom.match_mode}"
                f"（可用: {', '.join(MATCH_MODES)}）"
            )
        if len(atom.region) != 4:
            errors.append(f"{key}: 搜索区域必须包含 x,y,width,height")
            continue
        x, y, width, height = atom.region
        ref_width, ref_height = atom.reference_size
        if x < 0 or y < 0 or width <= 0 or height <= 0:
            errors.append(f"{key}: 搜索区域必须为非负且宽高大于零: {atom.region}")
        elif x >= ref_width or y >= ref_height:
            errors.append(
                f"{key}: 搜索区域起点超出基准画面 {atom.reference_size}: {atom.region}"
            )

    page_keys: set[str] = set()
    for page in profile.pages:
        if page.key in page_keys:
            errors.append(f"页面键重复: {page.key}")
        page_keys.add(page.key)
        references = (*page.required, *page.forbidden, *(key for group in page.any_of for key in group))
        for reference in references:
            if reference not in atom_keys:
                errors.append(f"{page.key}: 引用不存在: {reference}")
    return errors
