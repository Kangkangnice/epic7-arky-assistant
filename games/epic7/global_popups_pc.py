"""「解锁缘分」全局弹窗扩展（包装 ``_find_popup`` 的轻量方案，双端通用）。

当前双端都由 main.py 安装 ``install_pc_only_popups``（保留既有函数名）。
包装 ``Epic7GlobalPopupGuard._find_popup``，复用连续两帧确认、点击预算、间隔、熔断、
诊断与异常机制。正常入口共享模板；历史 PC 离线回放可用允许覆盖的 TemplateDir，
不能把该回放策略当成线上默认。标题与 OK 必须同时命中，缺失则不发动作。

判据（2026-11-07 全库取证，脚本 ``runtime_logs/_probe_1110_relationship_unlock.py``）
------------------------------------------------------------------------------
* 标题「解锁缘分」= **排他判据**，只裁四个字，不含会变的角色名 / 头像 / 正文。
  正例 1.0000，全库 381 张可比夹具负例最高 **0.4761**
  （``epic7_knights_donation/support_confirm.png``），阈值 0.82 ⇒ 余量 0.3439。
  其它 22 张全局弹窗夹具最高 0.4292。
* 金色 OK 按钮 = **只定位点击点**，不参与判定。正例 1.0000、中心 (957, 825)；
  在别的全局弹窗上最高 0.4124，远低于 0.85。
* 两者缺一 ⇒ 返回 None **不动手**：这层必须点 OK，屏幕中心底下是角色头像，
  不许拿一个猜的坐标顶上（``web_network_error`` 那颗 ✕ 的教训）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from auto_game_unified.core.matcher import Match, find_template, load_template
from auto_game_unified.games.epic7.global_popups import _MAX_POPUP_CLICKS
from auto_game_unified.games.epic7.shared_text import confirm_text_template

if TYPE_CHECKING:
    from auto_game_unified.games.epic7.global_popups import Epic7GlobalPopupGuard


_REFERENCE_SIZE = (1982, 1132)
# 从 1982x1132 的 PC 诊断帧上量：标题四字 bbox (862,310) 205x55；
# OK 按钮 bbox (805,775) 305x100。两块区域都留了一圈余量。
_TITLE_REGION = (800, 270, 420, 130)
_OK_REGION = (760, 730, 480, 180)
# 与 ``global_popups._GAME_NOTICE_TITLE_THRESHOLD`` / ``_CLOSE_THRESHOLD`` 同档，
# 不另立口径：负例余量 0.3439 / 0.4376，无需调阈值。
_TITLE_THRESHOLD = 0.82
_OK_THRESHOLD = 0.85


@dataclass(frozen=True)
class RelationshipUnlockTemplates:
    """双端「解锁缘分」弹窗：title 判页，ok 定位；缺任一模板则不启用。"""

    title: np.ndarray | None
    ok: np.ndarray | None


def load_relationship_unlock_templates(template_dir) -> RelationshipUnlockTemplates:
    """按传入目录策略加载；正常双端共享图，允许覆盖的离线 PC 目录可选 pc/ 图。"""
    title = template_dir / "relationship_unlock_title.png"
    ok = template_dir / "relationship_unlock_ok.png"
    if not (title.exists() and ok.exists()):
        return RelationshipUnlockTemplates(title=None, ok=None)
    return RelationshipUnlockTemplates(
        title=load_template(str(title)),
        ok=load_template(str(ok)),
    )


def find_relationship_unlock_ok(
    screen: np.ndarray,
    templates: RelationshipUnlockTemplates,
) -> Match | None:
    """认出「解锁缘分」⇒ 返回 OK 的点击点；任一锚点不成立 ⇒ None（不动手）。"""
    if templates.title is None or templates.ok is None:
        return None
    title = find_template(
        screen,
        templates.title,
        _TITLE_THRESHOLD,
        region=_TITLE_REGION,
        reference_size=_REFERENCE_SIZE,
    )
    if title is None:
        title = confirm_text_template(
            screen, templates.title, _TITLE_REGION, "解锁缘分", _REFERENCE_SIZE,
            threshold=_TITLE_THRESHOLD, white_text=True,
        )
    if title is None:
        return None
    ok = find_template(
        screen,
        templates.ok,
        _OK_THRESHOLD,
        region=_OK_REGION,
        reference_size=_REFERENCE_SIZE,
    )
    if ok is None:
        return None
    return Match(ok.center, min(title.score, ok.score))


def install_pc_only_popups(
    guard: "Epic7GlobalPopupGuard",
    template_dir,
) -> "Epic7GlobalPopupGuard":
    """把双端缘分弹窗挂到既有守卫的判据链最前面，返回同一个 guard 对象。

    缺模板时返回原守卫；同一守卫只安装一次。

    包装的是 ``_find_popup`` 而不是 ``__call__``：前者只回答「现在是哪层弹窗、
    点哪、叫什么、失败怎么报」，后者负责连续两帧确认 / 点击预算 / 熔断 / 存诊断。
    挂在前者的返回值契约上，等于让新弹窗**完全继承**既有安全机制，不需要复制
    一套循环，也不会引入第二个「最多点几次」的常量。
    """
    templates = load_relationship_unlock_templates(template_dir)
    if templates.title is None:
        return guard
    # 防重入：同一实例重复安装会套出多层闭包（虽然 main.py 只调一次）。
    if getattr(guard, "_pc_only_popups_installed", False):
        return guard

    original_find_popup = guard._find_popup

    def _find_popup_with_pc_only(screen: np.ndarray, **kwargs):
        match = find_relationship_unlock_ok(screen, templates)
        if match is not None:
            return (
                match,
                "relationship_unlock",
                "dismiss-relationship-unlock",
                "relationship_unlock_failed",
                f"「解锁缘分」弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
            )
        # 关键字原样透传：``allow_battle_start`` 是「战斗开始」确认的许可窗口，
        # 包装层不能替它做决定（漏传会让守卫按默认值放行或直接 TypeError）。
        return original_find_popup(screen, **kwargs)

    guard._find_popup = _find_popup_with_pc_only
    guard._pc_only_popups_installed = True
    return guard
