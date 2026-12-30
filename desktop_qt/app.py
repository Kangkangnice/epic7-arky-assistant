"""桌面界面（Qt / Fluent，唯一交互界面）。

启动：``python -m auto_game_unified.desktop_qt``，``desktop`` 入口也转发至此。
依赖安装见 CONTRIBUTING.md；使用行为见 docs/USER_GUIDE.md。

``desktop.controller.DesktopController`` 维护与界面无关的勾选、次数、后端及启动准入；
界面负责呈现状态并转发用户操作。会话自动保存上次配置，不提供多套命名配置。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import html
import os
from pathlib import Path
import sys
import subprocess
import threading
import time

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QStyleFactory,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    MessageBox,
    NavigationItemPosition,
    PrimaryPushButton,
    PushButton,
    SegmentedWidget,
    SwitchButton,
    ToolButton,
    getFont,
    setTheme,
    setThemeColor,
    Theme,
)
from auto_game_unified.desktop_qt.typography import (
    BodyLabel,
    CaptionLabel,
    SubtitleLabel,
    StrongBodyLabel,
    TitleLabel,
)

from auto_game_unified.core import telemetry_poc
from auto_game_unified.core.autoclicker import AutoClicker
from auto_game_unified.core.countdown import compact_reminder
from auto_game_unified.core.data_paths import data_root
from auto_game_unified.core import qqbot_config
from auto_game_unified.desktop import session
from auto_game_unified.desktop.catalog import (
    BACKEND_LABELS,
    GROUP_EMPHASIS,
    NOTE_HEADING,
    NOTICE_ITEMS,
    PRODUCT_VERSION,
    ROUTE_EMPHASIS,
    STARTUP_HINTS,
    USAGE_INTRO,
    USAGE_ITEMS,
    USAGE_TITLE,
    group_description,
    grouped_routes,
    route_by_name,
    routes_in_group,
)
from auto_game_unified.core.build_identity import current_build_identity
from auto_game_unified.desktop.controller import DesktopController
from auto_game_unified.core.pc_window import Epic7PcWindow, PC_INPUT_BACKGROUND
from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session, current_session
from auto_game_unified.desktop.diagnostics import (
    append_preflight_log, environment_log_lines, environment_summary, environment_trace_events,
    export_diagnostics, recorded_preflight,
)
from auto_game_unified.desktop.environment_selection import (
    EnvironmentCandidate,
    discover_environment_targets,
    verify_environment_target,
)
from auto_game_unified.desktop.graceful_exit import EmulatorQuitGate
from auto_game_unified.desktop.onboarding import has_consent, record_consent
from auto_game_unified.desktop.preflight import (
    PreflightReport,
    PreflightStatus,
    preflight_failure_hint,
    run_preflight,
    template_root_for_backend,
    validate_start_plan,
)
from auto_game_unified.desktop.run_progress import (
    OUTCOME_LABELS,
    elapsed_of,
    extract_run_result,
    parse_result_details,
)
from auto_game_unified.desktop.shutdown import (
    SHUTDOWN_DELAY_SECONDS,
    ShutdownScheduler,
)
from auto_game_unified.desktop.update_check import DISABLE_ENV, check_for_update
from auto_game_unified.desktop.worker import WorkerController
from auto_game_unified.desktop_qt.update_dialog import (
    UpdateDialog, acknowledge_startup, blocked_reason, start_helper,
)
from auto_game_unified.desktop_qt import brand, design_tokens as t
from auto_game_unified.desktop_qt.typography import set_label_color
from auto_game_unified.desktop_qt.mascot import ArkyAnimation, ArkyMascot
from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog
from auto_game_unified.desktop_qt.qqbot_dialog import QQNotifyDialog
from auto_game_unified.games.epic7.route_options import CUSTOM_COUNT_MAX, options_for
from auto_game_unified.desktop_qt.floating import FloatingRunner
from auto_game_unified.desktop_qt.onboarding import prompt_consent
from auto_game_unified.desktop_qt.style import (
    HEADING,
    PixelBackground,
    PixelCheckBox as CheckBox,
    PixelPanel,
    apply_c1_palette,
    apply_pixel_style,
)

ROOT = Path(__file__).resolve().parents[1]
REPO_PARENT = ROOT.parent
TEMPLATE_ROOT = ROOT / "games" / "epic7" / "templates"
DATA_ROOT = data_root()

# 停止宽限30秒，防止工作进程卡在底层调用而无法轮询停止信号。
# 实测88次正常停止均在1~2秒退出、2次没有结束记录；保留宽限，避免误杀正常退出。
STOP_GRACE_MS = 30_000
# 宽限期内的轮询间隔 —— 只决定「多久发现它其实已经退了」，不是超时精度。
STOP_POLL_MS = 500


def _icon_label(name: str, parent: QWidget, size: int = 22) -> QLabel:
    label = QLabel(parent)
    label.setPixmap(brand.icon_pixmap(name, size, device_pixel_ratio=label.devicePixelRatioF()))
    return label


def _panel_title(text: str, parent: QWidget) -> StrongBodyLabel:
    label = StrongBodyLabel(text, parent)
    label.setStyleSheet(f"color: {HEADING};")
    return label


def _detail_html(text: str, emphasis: tuple[str, ...] = ()) -> str:
    """把纯文本说明转成带真实强调的富文本，保留分点与换行。

    确认稿要求「注意事项」与不可逆风险真正加粗，而不是把 Markdown 星号原样
    显示给玩家。加粗短语由 catalog 的数据给出，界面只负责渲染；尖括号等字符
    先转义，避免说明文字里的符号破坏富文本。
    """
    phrases = tuple(phrase for phrase in emphasis if phrase)
    lines: list[str] = []
    for line in text.split("\n"):
        escaped = html.escape(line)
        if line.strip() == NOTE_HEADING:
            lines.append(f"<b>{escaped}</b>")
            continue
        for phrase in phrases:
            if phrase in line:
                escaped = escaped.replace(
                    html.escape(phrase), f"<b>{html.escape(phrase)}</b>"
                )
                break
        lines.append(escaped)
    return "<br>".join(lines)


# ── 运行日志页：结论带与结果行的配色 ────────────────────────────────────────
# 与 ``style.py`` 的调色板同源，只是这里要按状态取色，写成表比散落在各处的
# ``setStyleSheet`` 更好核对。
_TONE_COLORS = t.TONE_COLORS
_TONE_ICONS = {
    "success": "check",
    "warning": "warning",
    "danger": "error",
    "info": "running",
    "muted": "pending",
}
# 运行进度里的状态名 → 结果卡用的词。**只保留一套词**：与 ``每日任务结果：``
# 那几行里的状态词一致（完成 / 未完成 / 失败 / 已停止 / 未执行），另外补上只有界面
# 才有的几种（待确认 / 进行中 / 待执行）。``resource_exhausted`` 现在表示「已证明
# 资源限制、目标还差一部分」，写「未完成」；自然终点在汇总里已经是「完成」。
_ROW_WORDS = {
    "success": "完成",
    "resource_exhausted": "未完成",
    "failure": "失败",
    "skipped": "未执行",
    "awaiting_confirmation": "待确认",
    "stopped": "已停止",
    "running": "进行中",
    "pending": "待执行",
}
# 行颜色与最终显示词同源，避免进度状态与结果明细不一致。
_WORD_TONES = {
    "完成": "success",
    "正常结束": "success",
    # 旧存档 / 旧日志里的词仍按历史成功色显示，读入时会被归一成「未完成」。
    "无剩余内容": "success",
    "未完成": "warning",
    "失败": "danger",
    "未执行": "warning",
    "当前环境不支持": "warning",
    "待确认": "warning",
    "已停止": "warning",
    "进行中": "info",
    "待执行": "muted",
}
# 统计行按这个顺序排；顺序固定，用户每次扫一眼都在同一列。
# 失败排在最前：出问题的那一轮，读者要先看到红色那个数。
# 自然终点计入完成，资源限制计入未完成。
_STAT_ORDER = ("失败", "已停止", "待确认", "未执行", "完成", "正常结束", "未完成", "进行中", "待执行")
_VERDICT_COLORS = {
    "success": t.SUCCESS,
    "failure": t.DANGER_TEXT,
    "resource_exhausted": t.WARNING,
    "stopped": t.WARNING,
    "awaiting_confirmation": t.WARNING,
    "skipped": t.WARNING,
}


class _ReminderLabel(QLabel):
    """底部「完成后关机」那一行里的提醒：窄窗口下右侧省略，完整话留在悬停提示里。

    动作栏右侧还有四个按钮，860 px 宽时留给这句的只有几十像素；直接给整句会让
    「开始任务」被挤出窗口。省略不丢信息：``tooltip`` 里始终是完整文案。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        # 与 BodyLabel 同一套字号（qfluentwidgets 的 BodyLabel 无法安全继承：
        # 它的 ``__init__`` 用 singledispatch 重入自身，子类会被递归调用）。
        self.setFont(getFont(14))
        self._full_text = ""
        self._alert = False
        self.setMinimumWidth(0)

    def set_reminder(self, text: str, alert: bool) -> None:
        self._full_text = text
        self._alert = alert
        self.updateGeometry()
        self._apply_style()
        self.setToolTip(text)
        self._apply_elide()

    def _apply_style(self) -> None:
        # C1 背景固定为深蓝，普通态不能跟随系统切换成黑色。
        color = t.WARNING if self._alert else t.INK
        weight = " font-weight: 600;" if self._alert else ""
        self.setStyleSheet(f"QLabel {{ color: {color};{weight} }}")

    def sizeHint(self) -> QSize:  # noqa: N802 —— Qt 的命名
        # 让布局按「完整文案」要位置：挤不下时按压出来的宽度省略（见 resizeEvent）。
        return QSize(
            self.fontMetrics().horizontalAdvance(self._full_text) + 2,
            super().sizeHint().height(),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 —— Qt 的命名
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        metrics = self.fontMetrics()
        self.setText(
            metrics.elidedText(self._full_text, Qt.ElideRight, max(1, self.width()))
        )


@dataclass(frozen=True)
class _ResultRow:
    """结果卡里的一行。两种来源（运行进度 / 存档明细）都先变成它再渲染。"""

    index: int
    label: str
    status: str
    tone: str
    meta: str = ""
    note: str = ""
    reason: str = ""
    text: str = ""
    mode: str = ""

    @property
    def full_text(self) -> str:
        return "；".join(part for part in (self.text, self.note, self.reason) if part)


def _metrics_html(rows: tuple[_ResultRow, ...]) -> str:
    """一行把话说全：各状态条数相加必须等于本轮项数。"""
    if not rows:
        return ""
    parts = []
    for word in _STAT_ORDER:
        count = sum(row.status == word for row in rows)
        if not count:
            continue
        tone = next(row.tone for row in rows if row.status == word)
        parts.append(f"{word} <b style='color:{_TONE_COLORS[tone]}'>{count}</b>")
    return "　　".join(parts)


class _Bridge(QObject):
    """后台线程 → 主线程的唯一通道（PySide6 跨线程 emit 自动走 queued connection）。"""

    discovery_done = Signal(object)      # (EnvironmentCandidate, ...) 或 Exception
    check_done = Signal(object)          # (backend, PreflightReport) 或 Exception
    start_done = Signal(object, object)  # (PreflightReport 或 None, Exception 或 None)
    update_done = Signal(object)         # UpdateInfo 或 None


class _RouteTitle(QPushButton):
    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setMinimumHeight(20)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid transparent; padding: 0; }"
            "QPushButton:focus { border-color: #f2c76d; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 1, 2, 1)
        self.caption = QLabel(self)
        font = self.caption.font()
        font.setPixelSize(13)
        font.setBold(True)
        self.caption.setFont(font)
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setStyleSheet("QLabel { color: #f1f5ff; background: transparent; }")
        self.caption.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout.addWidget(self.caption)
        self.set_label(text)

    def set_label(self, text: str) -> None:
        self.caption.setText(text)
        self.setAccessibleName(text)


class QtDesktopWindow(FluentWindow):
    """Fluent 风格主窗口：左导航（任务 / 日志 / 关于），业务状态全交给 controller。"""

    def __init__(
        self,
        *,
        controller: DesktopController,
        worker: WorkerController,
        data_root: Path,
        template_root: Path,
    ) -> None:
        super().__init__()
        self.controller = controller
        self.worker = worker
        self.data_root = Path(data_root)
        self.template_root = Path(template_root)
        self._session_path = session.session_path(self.data_root)
        self._bridge = _Bridge()
        self._bridge.discovery_done.connect(self._on_discovery_done)
        self._bridge.check_done.connect(self._on_check_done)
        self._bridge.start_done.connect(self._on_start_done)
        self._bridge.update_done.connect(self._on_update_done)
        self._route_checks: dict[str, CheckBox] = {}
        self._route_orders: dict[str, CaptionLabel] = {}
        self._route_spins: dict[str, QSpinBox] = {}
        self._group_checks: dict[str, CheckBox] = {}
        # 只给声明了可选项的路线建「设置」入口。
        self._route_option_buttons: dict[str, QPushButton] = {}
        self._route_tiles: dict[str, PixelPanel] = {}
        self._route_tile_controls: dict[str, tuple[QLabel, _RouteTitle, QLabel]] = {}
        self._route_counts: dict[str, QWidget] = {}
        self._route_params: dict[str, QWidget] = {}
        self._route_setting_cells: dict[str, QWidget] = {}
        self._route_grids: dict[str, QGridLayout] = {}
        self._list_heads: list[QWidget] = []
        self._list_view = True
        self._route_columns = 3
        self._shown_rows: tuple[_ResultRow, ...] = ()
        # 最近一轮的逐条明细（``ResultLine``）：行渲染与首屏还原都从这里取。
        self._detail_rows: tuple = ()
        self._detail_by_label: dict[str, object] = {}
        # 日志卡的展开状态与高度上下限（上下限由窗口高度决定，见 _apply_compact_layout）。
        self._log_expanded = True
        self._float_return_page: QWidget | None = None
        self._minimize_from_float = False
        # 说明卡当前显示的是哪条路线（None = 显示分组说明或全局使用说明）。
        # 切窗口后端时要靠它重算标题下面那行「这条能不能跑」。
        self._detail_mode: str | None = None
        self._detail_group: str | None = None
        self._detail_usage = True
        self._suspend_events = False
        self._checking = False
        self._closing = False
        self._close_after_report = False
        self._close_after_check = False
        self._pc_session_error: str | None = None
        self._pc_ownership: WindowSession | None = None
        self._last_running = False
        # 启动须知确认状态；主窗口显示前必须完成确认。
        self.consented = has_consent(self.data_root)
        self._update_info = None
        # 连点器是**独立于路线**的通用工具：一个后台线程 + 一组固定坐标，
        # 业务状态全在 core/autoclicker.py。这里只持有它，好让两件事互斥：
        # 每日任务在跑时不许开连点，连点在跑时不许开始任务。
        self.autoclicker = AutoClicker()
        # 自动关机默认关闭且不持久化；每次启动须用户显式开启。
        self.shutdown = ShutdownScheduler()
        # 关机前请求模拟器退出，避免强制关机损坏驱动状态。
        self.emulator_quit = EmulatorQuitGate()
        # 用户点过「安全停止」⇒ 这一轮不是「跑完」，不触发关机。
        # 单独记标记而不是只看退出码：卡死被强杀时退出码是 1（与「运行失败」同码），
        # 光看退出码会把「我按了停止」误判成「它自己跑失败了」。
        self._stop_requested_by_user = False
        self._stopped_route = ""
        # 本次失败生成的诊断包路径。失败卡片的两个动作都从这里取，避免再解析文本。
        self._last_result_exit_code: int | None = None
        # 关机倒计时的收尾计时器（到点就把「取消关机」按钮收起来）。第一次排定才建。
        self._shutdown_timer: QTimer | None = None
        # 等模拟器退出的轮询计时器（每秒问一次）。第一次用到才建。
        self._shutdown_wait_timer: QTimer | None = None
        # 停止兜底的计时器（见 _start_stop_watchdog）。第一次点停止时才建。
        self._stop_timer: QTimer | None = None
        self._stop_deadline = 0.0

        previous = session.load(self._session_path)
        self._restored_report_name = (
            previous.last_run.report_name if previous is not None and previous.last_run else None
        )
        if previous is not None:
            controller.apply_session(previous)
        # 界面已不提供前台模式选项；旧存档里的显式前台选择不再生效，界面启动恒为后台。
        # 命令行与 EPIC7_PC_INPUT_MODE 环境变量的前台通道不受影响。
        controller.pc_input_mode = PC_INPUT_BACKGROUND
        # QQ 通知凭证存在独立的加密文件里。未保存本机配置时，子进程沿用系统环境变量。
        self._qqbot_config = qqbot_config.load(self.data_root)
        controller.qqbot_env = self._qqbot_config.environ()

        strip_pos = None
        if previous is not None and previous.ball_pos is not None:
            try:
                strip_pos = (int(previous.ball_pos["x"]), int(previous.ball_pos["y"]))
            except (KeyError, TypeError, ValueError):
                pass
        self.run_animation = ArkyAnimation(self)
        self.floating = FloatingRunner(strip_pos, animation=self.run_animation)
        self._build_task_page()
        self._build_log_page()
        self._build_tools_page()
        self._build_about_page()
        self._build_sidebar()
        self.floating.position_changed.connect(self._save_strip_position)
        self.floating.open_main_requested.connect(self._return_to_main_window)
        self.floating.minimize_requested.connect(self._minimize_floating_to_taskbar)
        self.floating.stop_clicked.connect(self._on_stop_clicked)
        self.floating.presentation_changed.connect(self._render_run)
        self._sync_from_controller()
        self._refresh_qqbot_button()
        self._render_run()
        self._show_usage_detail()
        # 上次跑完的结算留在存档里：打开软件就能看到，不用先跑一轮。
        if previous is not None and previous.last_run is not None:
            self._show_run_result(
                previous.last_run.at,
                previous.last_run.summary,
                previous.last_run.details,
                previous.last_run.exit_code,
            )

        self.setWindowTitle(f"{brand.APP_NAME}  {PRODUCT_VERSION}")
        self.setWindowIcon(brand.app_icon())
        # 禁用原生透明效果后直接画底色，避免首次显示时标题栏还使用透明背景。
        self.setMicaEffectEnabled(False)
        window_color = QColor("#152640")
        self.setCustomBackgroundColor(window_color, window_color)
        self.backgroundColorAni.stop()
        self.setBackgroundColor(window_color)
        self.navigationInterface.setExpandWidth(164)
        self.navigationInterface.setMinimumExpandWidth(860)
        self.navigationInterface.setCollapsible(False)
        self.navigationInterface.setMenuButtonVisible(False)
        self.navigationInterface.setReturnButtonVisible(False)
        self.navigationInterface.setIndicatorAnimationEnabled(False)
        self.navigationInterface.panel.layout().setContentsMargins(6, 22, 6, 9)
        self.widgetLayout.setContentsMargins(0, 36, 0, 0)
        self.titleBar.setFixedHeight(36)
        self.titleBar.iconLabel.hide()
        self.titleBar.titleLabel.hide()
        self.stackedWidget.setAnimationEnabled(False)
        # 首屏默认只占可用屏幕的一半左右，用户自己拖大；不要一开就铺满。
        # ⚠️ 不能写死像素：4K 与 1080p 上「1180x800」的含义完全不同。
        self.setMinimumSize(860, 560)
        self.resize(*self._initial_size())
        self._restore_geometry(previous)
        QTimer.singleShot(0, self._clamp_window_frame)
        self.navigationInterface.expand(useAni=False)
        apply_pixel_style(self)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_worker)
        self._poll_timer.start(120)

    # ── 构建界面 ────────────────────────────────────────────────────────────

    def _build_sidebar(self) -> None:
        panel = self.navigationInterface.panel
        header = QWidget(panel)
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 16)
        header_layout.setSpacing(1)
        self.sidebar_mascot = ArkyMascot(header, height=112)
        header_layout.addWidget(self.sidebar_mascot)
        name = SubtitleLabel(brand.APP_NAME, header)
        name.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(name)
        subtitle = CaptionLabel("ARKY ASSISTANT", header)
        subtitle.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(subtitle)
        divider = QFrame(header)
        divider.setFixedHeight(1)
        divider.setStyleSheet("background: #3a5878;")
        header_layout.addSpacing(13)
        header_layout.addWidget(divider)
        panel.layout().insertWidget(0, header)
        self.sidebar_landscape = PixelBackground("sidebar", panel)
        self.sidebar_landscape.setFixedHeight(94)
        panel.bottomLayout.insertWidget(0, self.sidebar_landscape)
        version = CaptionLabel(PRODUCT_VERSION, panel)
        version.setAlignment(Qt.AlignCenter)
        panel.bottomLayout.addWidget(version)

    def _build_task_page(self) -> None:
        page = QWidget(self)
        page.setObjectName("taskView")
        outer = self.task_content_layout = QVBoxLayout(page)
        outer.setContentsMargins(t.SPACE_LG, t.SPACE_SM, t.SPACE_LG, t.SPACE_MD)
        outer.setSpacing(t.SPACE_SM)

        self.task_banner = PixelBackground("banner", page)
        self.task_banner.setFixedHeight(56)
        heading = QHBoxLayout(self.task_banner)
        heading.setContentsMargins(t.SPACE_MD, t.SPACE_XS, t.SPACE_MD, t.SPACE_XS)
        heading.addWidget(_icon_label("nav-tasks", self.task_banner, 24))
        title = TitleLabel("任务中心", self.task_banner)
        title.setStyleSheet(
            f"color: {t.HEADING}; background-color: rgba(10, 26, 43, 150);"
            " border-radius: 6px; padding: 3px 12px;"
        )
        heading.addWidget(title)
        heading.addStretch(1)
        subtitle = CaptionLabel(brand.APP_SUBTITLE, self.task_banner)
        subtitle.setStyleSheet(
            f"color: {t.INK}; background-color: rgba(10, 26, 43, 150);"
            " border-radius: 6px; padding: 3px 12px;"
        )
        heading.addWidget(subtitle)
        outer.addWidget(self.task_banner)
        outer.addWidget(self._build_status_card())
        middle = QHBoxLayout()
        middle.setSpacing(t.SPACE_MD)
        self.route_panel = self._build_route_scroll()
        self.detail_panel = self._build_detail_card()
        for panel in (self.route_panel, self.detail_panel):
            panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        middle.addWidget(self.route_panel, 5)
        middle.addWidget(self.detail_panel, 3)
        outer.addLayout(middle, 1)
        actions = PixelPanel(page)
        self.task_actions_panel = actions
        actions.setFixedHeight(76)
        actions.setLayout(self._build_action_bar())
        outer.addWidget(actions)
        self.addSubInterface(page, brand.icon("nav-tasks"), "任务中心", isTransparent=True)

    def _build_status_card(self) -> PixelPanel:
        card = PixelPanel(self)
        self.environment_panel = card
        card.setFixedHeight(44)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(t.SPACE_MD, 4, t.SPACE_MD, 4)
        layout.setSpacing(t.SPACE_SM)
        layout.addWidget(_panel_title("运行环境", card))
        self.backend_label = BodyLabel("自动识别", card)
        self.backend_label.setAccessibleName("运行环境识别结果")
        layout.addWidget(self.backend_label)
        self.status_icon = _icon_label("pending", card, 16)
        self.status_label = BodyLabel("等待环境检测", card)
        self.status_label.setWordWrap(False)
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.status_label.setAlignment(Qt.AlignCenter)
        status_row = QHBoxLayout()
        status_row.setSpacing(t.SPACE_XS)
        status_row.addStretch(1)
        status_row.addWidget(self.status_icon)
        status_row.addWidget(self.status_label)
        status_row.addStretch(1)
        layout.addLayout(status_row, 1)
        self.restore_border_button = PushButton(brand.icon("repeat"), "恢复窗口边框", card)
        self.restore_border_button.clicked.connect(self._on_restore_border_clicked)
        self.restore_border_button.setVisible(False)
        layout.addWidget(self.restore_border_button)
        self.check_button = PushButton(brand.icon("refresh"), "检测环境", card)
        self.check_button.clicked.connect(self._on_check_clicked)
        layout.addWidget(self.check_button)
        self.hint_label = ToolButton(brand.icon("nav-about", 20), card)
        self.hint_label.setAccessibleName("运行环境提示")
        self.hint_label.setFixedSize(32, 32)
        self.hint_label.setIconSize(QSize(20, 20))
        self.hint_label.clicked.connect(self._show_environment_hint)
        layout.addWidget(self.hint_label)
        return card

    def _show_environment_hint(self) -> None:
        # 单行环境栏不能靠截断丢失完整的异常原因；键盘用户也能点开查看。
        status = self.status_label.toolTip() or self.status_label.text()
        startup = self.hint_label.toolTip()
        report = self.controller.preflight_report
        summary = environment_summary(self.data_root, self.controller.selected_backend,
                                      getattr(report, "detection_id", None))
        self._notify("info", "运行环境提示", "\n".join(item for item in (status, summary, startup) if item))

    def _on_reminder_toggled(self, checked: bool) -> None:
        if self._suspend_events:
            return
        self.controller.countdown_reminder = bool(checked)
        self._save_session()
        self._refresh_reminder()
        self._append_log(
            "已开启「游戏提醒」：任务结束后读取支线刷新倒计时与月光剧场免费状态"
            "（同一账号 24 小时内只读一次）。"
            if checked
            else "已关闭「游戏提醒」：任务结束后不再读取支线刷新倒计时。"
        )

    def _refresh_reminder(self) -> None:
        enabled = self.controller.countdown_reminder
        self.reminder_switch.setChecked(enabled)
        if not enabled:
            self.reminder_label.set_reminder("提醒已关闭", False)
            self.reminder_label.setToolTip(
                "提醒已关闭。开启后任务结束会读取支线倒计时与月光剧场免费次数；"
                "同一账号 24 小时内只读取一次。"
            )
            return
        text, alert = compact_reminder()
        # 只有支线到期才加粗换成警示黄；有免费次数等正常状态保持素色（见 _ReminderLabel）。
        self.reminder_label.set_reminder(text, alert)
        self.reminder_label.setToolTip(
            f"{text}\n任务结束会读取一次；同一账号 24 小时内只读取一次。"
        )

    # ── QQ 通知（可选） ─────────────────────────────────────────────────────

    def _on_qqbot_clicked(self) -> None:
        dialog = QQNotifyDialog(
            self,
            data_root=self.data_root,
            config=self._qqbot_config,
            on_saved=self._on_qqbot_saved,
        )
        dialog.exec()

    def _on_qqbot_saved(self, config: qqbot_config.QQBotConfig) -> None:
        self._qqbot_config = config
        # 只影响下一轮：工作进程的环境变量在启动那一刻才组装。
        self.controller.qqbot_env = config.environ()
        self._refresh_qqbot_button()
        notice = qqbot_config.effective(config)
        if notice.source == qqbot_config.SOURCE_LOCAL:
            self._append_log(
                f"QQ 通知已启用：任务结果会私聊发到 {notice.masked_openid}。"
            )
        elif notice.source == qqbot_config.SOURCE_SYSTEM:
            self._append_log(
                "QQ 通知：本机配置已清除，当前使用系统配置，"
                f"接收者 {notice.masked_openid}。"
            )
        else:
            self._append_log("QQ 通知已关闭：任务结束不再推送。")

    def _refresh_qqbot_button(self) -> None:
        notice = qqbot_config.effective(self._qqbot_config)
        self.qqbot_button.setText(notice.button_text())
        self.qqbot_button.setToolTip(f"QQ 通知：{notice.hint_line()}")

    def _build_route_scroll(self) -> QWidget:
        page = PixelPanel(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 7, 8, 8)
        layout.setSpacing(6)
        heading = QHBoxLayout()
        heading.addWidget(_panel_title("任务清单", page))
        heading.addStretch()
        self.selection_summary = CaptionLabel("已选 0 项", page)
        heading.addWidget(self.selection_summary)
        self.clear_plan_button = PushButton("清空", page)
        self.clear_plan_button.clicked.connect(self._clear_plan)
        heading.addWidget(self.clear_plan_button)
        self.only_selected = CheckBox("仅已选", page)
        self.only_selected.toggled.connect(self._reflow_routes)
        filters = QHBoxLayout()
        filters.addWidget(self.only_selected)
        filters.addStretch(1)
        self.layout_button = PushButton("卡片视图", page)
        self.layout_button.setCheckable(True)
        self.layout_button.setChecked(True)
        self.layout_button.toggled.connect(self._set_route_view)
        filters.addWidget(self.layout_button)
        layout.addLayout(heading)

        tabs = self.route_tabs = SegmentedWidget(page)
        tabs.hBoxLayout.setSpacing(4)
        layout.addWidget(tabs)
        group_filters = QStackedWidget(page)
        group_filters.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        group_filters.setFixedHeight(26)
        filters.insertWidget(0, group_filters)
        layout.addLayout(filters)
        stack = QStackedWidget(page)
        layout.addWidget(stack, 1)

        groups = grouped_routes()
        group_indexes = {group: index for index, (group, _) in enumerate(groups)}
        for group, routes in groups:
            group_page = QWidget(stack)
            group_layout = QVBoxLayout(group_page)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(4)
            group_box = CheckBox("全选", group_filters)
            group_box.toggled.connect(lambda checked, g=group: self._on_group_toggled(g, checked))
            self._group_checks[group] = group_box
            group_filters.addWidget(group_box)
            scroll = QScrollArea(group_page)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setFrameShape(QFrame.NoFrame)
            holder = QWidget(scroll)
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 0, 2)
            column.setSpacing(0)
            list_head = QWidget(holder)
            list_head.setStyleSheet("background-color: #152d49;")
            list_head.setFixedHeight(22)
            header = QGridLayout(list_head)
            header.setContentsMargins(6, 0, 6, 0)
            header.addWidget(CaptionLabel("序", list_head), 0, 0, Qt.AlignCenter)
            header.addWidget(QWidget(list_head), 0, 1)
            header.addWidget(QWidget(list_head), 0, 2)
            header.addWidget(CaptionLabel("路线名称", list_head), 0, 3)
            header.addWidget(CaptionLabel("执行参数", list_head), 0, 4, Qt.AlignCenter)
            header.addWidget(CaptionLabel("设置", list_head), 0, 5, Qt.AlignCenter)
            self._list_heads.append(list_head)
            column.addWidget(list_head)
            grid = QGridLayout()
            grid.setSpacing(6)
            self._route_grids[group] = grid
            column.addLayout(grid)
            for route in routes:
                self._make_route_tile(route.mode, holder)
            column.addStretch()
            scroll.setWidget(holder)
            group_layout.addWidget(scroll, 1)
            stack.addWidget(group_page)
            tabs.addItem(group, group)
            tabs.widget(group).setAccessibleName(group)

        def show_group(group: str) -> None:
            stack.setCurrentIndex(group_indexes[group])
            group_filters.setCurrentIndex(group_indexes[group])
            self._show_group_detail(group)

        tabs.setCurrentItem(groups[0][0])
        tabs.currentItemChanged.connect(show_group)
        self._set_route_view(True)
        return page

    def _make_route_tile(self, mode: str, parent: QWidget) -> None:
        route = route_by_name(mode)
        card = PixelPanel(parent, tone="tile")
        card.setToolTip(route.description)
        tile = QGridLayout(card)
        tile.setContentsMargins(5, 4, 5, 5)
        tile.setSpacing(2)
        order_label = CaptionLabel("—", card)
        order_label.setAlignment(Qt.AlignCenter)
        order_label.setFixedWidth(22)
        self._route_orders[mode] = order_label
        box = CheckBox("", card)
        box.setAccessibleName(route.display_label)
        box.setEnabled(route.selectable)
        if not route.selectable:
            box.setToolTip(route.disabled_hint)
        box.toggled.connect(lambda checked: self._on_route_toggled(mode, checked))
        box.clicked.connect(lambda: self._show_route_detail(mode))
        icon = brand.route_emblem(mode, card, size=27)
        title = _RouteTitle(route.display_label, card)
        if not route.selectable:
            title.caption.setStyleSheet(f"color: {t.DISABLED_INK};")
            title.setToolTip(route.disabled_hint)
        title.clicked.connect(lambda: self._show_route_detail(mode))
        counts = QWidget(card)
        counts_layout = QHBoxLayout(counts)
        counts_layout.setContentsMargins(0, 0, 0, 0)
        counts_layout.setSpacing(5)
        param = QWidget(counts)
        param_layout = QHBoxLayout(param)
        param_layout.setContentsMargins(0, 0, 0, 0)
        param_layout.setSpacing(4)
        if route.cycles_editable:
            spin = QSpinBox(param)
            style = QStyleFactory.create("Fusion")
            style.setParent(spin)
            spin.setStyle(style)
            palette = spin.palette()
            palette.setColor(QPalette.Base, QColor("#101e34"))
            palette.setColor(QPalette.Text, QColor("#f1f5ff"))
            spin.setPalette(palette)
            spin.setRange(route.min_cycles, CUSTOM_COUNT_MAX)
            spin.setButtonSymbols(QSpinBox.NoButtons)
            editor = spin.findChild(QLineEdit)
            editor.setStyleSheet(
                "QLineEdit { color: #f1f5ff; background-color: #101e34;"
                " border: 1px solid #6586aa; border-radius: 0; padding: 0 3px; font-size: 12px; }"
                "QLineEdit:focus { border-color: #f3c86d; }"
                "QLineEdit:disabled { color: #adbed4; }"
            )
            spin.setFixedSize(64, 24)
            spin.setAccessibleName(f"{route.display_label}次数")
            spin.setEnabled(route.selectable)
            spin.valueChanged.connect(lambda value: self._on_cycles_changed(mode, value))
            if mode == "shop_refresh":
                spin.setToolTip("填 0 仍会扫描当前货架，只关闭付费刷新。")
            self._route_spins[mode] = spin
            param_layout.addWidget(spin)
            count_unit = CaptionLabel("刷新" if mode == "shop_refresh" else "次", param)
        else:
            count_unit = CaptionLabel("自动执行", param)
            count_unit.setAlignment(Qt.AlignCenter)
            count_unit.setStyleSheet("color: #d3e1f1; background: #162d49; border: 1px solid #4b6e91;")
            count_unit.setFixedSize(64, 24)
        param_layout.addWidget(count_unit, 1, Qt.AlignCenter if not route.cycles_editable else Qt.Alignment())
        counts_layout.addWidget(param)
        settings: QWidget
        if options_for(mode):
            settings = QPushButton(brand.icon("settings"), "设置", counts)
            settings.setStyleSheet("QPushButton { padding: 0 3px; font-size: 11px; }")
            settings.setProperty("pixelRole", "settings")
            settings.setContentsMargins(0, 0, 0, 0)
            settings.setAccessibleName(f"{route.display_label}设置")
            settings.setToolTip(f"{route.display_label}设置")
            settings.setEnabled(route.selectable)
            settings.clicked.connect(lambda: self._on_route_options_clicked(mode))
            self._route_option_buttons[mode] = settings
        else:
            settings = CaptionLabel("—", counts)
            settings.setAlignment(Qt.AlignCenter)
        counts_layout.addWidget(settings)
        self._route_tiles[mode] = card
        self._route_tile_controls[mode] = (icon, title, count_unit)
        self._route_checks[mode] = box
        self._route_counts[mode] = counts
        self._route_params[mode] = param
        self._route_setting_cells[mode] = settings

    def _set_route_view(self, list_view: bool) -> None:
        self._list_view = list_view
        self.layout_button.setText("卡片视图" if list_view else "列表视图")
        compact = self.width() <= 1000
        self._route_columns = 2 if compact else 3
        box_width = 16 if compact else 18
        icon_width = 24
        param_width, settings_width = ((77, 51) if compact else (87, 68)) if list_view else (82, 58)
        # 以实际平台字体为准统一次数列，四位数字加上输入框边框和留白仍须完整展示。
        field_width = 64
        for field in self._route_spins.values():
            editor = field.findChild(QLineEdit)
            editor.ensurePolished()
            field_width = max(field_width, editor.fontMetrics().horizontalAdvance(str(CUSTOM_COUNT_MAX)) + 16)
        param_width += field_width - (52 if list_view and not compact else 48)
        gap = 3 if compact else 5
        for header in self._list_heads:
            layout = header.layout()
            layout.setHorizontalSpacing(gap)
            for column, width in enumerate((22, box_width, icon_width, 0, param_width, settings_width)):
                layout.setColumnMinimumWidth(column, width)
            layout.setColumnStretch(3, 1)
            header.setVisible(list_view)
        for mode, card in self._route_tiles.items():
            layout = card.layout()
            while layout.count():
                layout.takeAt(0)
            icon, title, _unit = self._route_tile_controls[mode]
            font = title.caption.font()
            font.setPixelSize(t.FONT_CAPTION)
            title.caption.setFont(font)
            box = self._route_checks[mode]
            counts = self._route_counts[mode]
            param, settings = self._route_params[mode], self._route_setting_cells[mode]
            field = self._route_spins.get(mode)
            if field is not None:
                field.setFixedWidth(field_width)
            param.setFixedWidth(param_width)
            settings.setFixedSize(settings_width, 24 if list_view else 26)
            if isinstance(settings, QPushButton):
                settings.setIconSize(QSize(13, 13) if compact else QSize(17, 17))
            counts.layout().setSpacing(gap)
            box.setFixedWidth(box_width)
            layout.setHorizontalSpacing(gap)
            for column in range(5):
                layout.setColumnMinimumWidth(column, 0)
                layout.setColumnStretch(column, int(column == (3 if list_view else 1)))
            order_label = self._route_orders[mode]
            order_label.setVisible(list_view)
            if list_view:
                icon.set_icon_size(icon_width)
                card.setFixedHeight(t.ROW_HEIGHT)
                layout.setColumnMinimumWidth(2, 0)
                layout.setContentsMargins(6, 0, 6, 0)
                layout.addWidget(order_label, 0, 0, Qt.AlignVCenter)
                layout.addWidget(box, 0, 1, Qt.AlignVCenter)
                layout.addWidget(icon, 0, 2)
                title.caption.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                layout.addWidget(title, 0, 3)
                layout.addWidget(counts, 0, 4)
            else:
                icon.set_icon_size(36)
                card.setFixedHeight(105 if compact else 104)
                layout.setContentsMargins(6, 5, 6, 5)
                layout.addWidget(icon, 0, 1, Qt.AlignCenter)
                layout.addWidget(box, 0, 0, Qt.AlignLeft | Qt.AlignTop)
                title.caption.setAlignment(Qt.AlignCenter)
                layout.addWidget(title, 1, 0, 1, 3, Qt.AlignVCenter)
                layout.addWidget(counts, 2, 0, 1, 3, Qt.AlignCenter)
                layout.setColumnMinimumWidth(2, box_width)
            self._set_route_order(mode)
        self._reflow_routes()

    def _set_route_order(self, mode: str) -> None:
        selection = self.controller.selection
        index = selection.index(mode) if mode in selection else -1
        order = f"{index + 1:02}" if index >= 0 else "—"
        title = self._route_tile_controls[mode][1]
        route = route_by_name(mode)
        label = route.display_label
        note = self.controller.route_note(mode) or route.disabled_hint
        skipped = index >= 0 and bool(note)
        marker = f"{order}!" if skipped else order
        title.set_label(f"{marker}  {label}" if not self._list_view and index >= 0 else label)
        order_label = self._route_orders[mode]
        order_label.setText(marker)
        set_label_color(order_label, t.DANGER_TEXT if skipped else t.WARNING if index >= 0 else t.MUTED)
        count = route.count_text(self.controller.cycles[mode])
        summary = f"执行顺序 {index + 1} · {label} · {count}" if index >= 0 else f"{label} · {count}"
        if note:
            summary += f"\n{'本次跳过：' if skipped else ''}{note}"
        order_label.setToolTip(summary)
        order_label.setAccessibleName(summary)
        title.setToolTip(summary)

    def _reflow_routes(self) -> None:
        columns = 1 if self._list_view else self._route_columns
        for group, routes in grouped_routes():
            grid = self._route_grids[group]
            grid.setSpacing(t.SPACE_XS if self._list_view else t.SPACE_SM)
            for col in range(3):
                grid.setColumnStretch(col, int(col < columns))
            index = 0
            for route in routes:
                card = self._route_tiles[route.mode]
                grid.removeWidget(card)
                visible = route.visible_on(self.controller.selected_backend) and (
                    not self.only_selected.isChecked() or route.mode in self.controller.selection
                )
                card.setVisible(visible)
                if visible:
                    selected = route.mode in self.controller.selection
                    if self._list_view:
                        tone = "listrow-selected" if selected else ("listrow-alt" if index % 2 else "listrow")
                    else:
                        tone = "selected" if selected else "tile"
                    card.set_tone(tone)
                    grid.addWidget(card, *divmod(index, columns))
                    index += 1

    @staticmethod
    def _list_widget(parent: QWidget) -> QListWidget:
        widget = QListWidget(parent)
        widget.setFrameShape(QFrame.NoFrame)
        widget.setIconSize(QSize(22, 22))
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        widget.setWordWrap(True)
        widget.setResizeMode(QListWidget.Adjust)
        widget.setTextElideMode(Qt.ElideNone)
        return widget

    def _build_detail_card(self) -> PixelPanel:
        card = PixelPanel(self)
        layout = QVBoxLayout(card)
        # 默认使用说明是本卡的常驻内容，1180x800 下应完整显示；留白收紧 2px，
        # 让最后一条加粗的窗口要求不落到滚动条后面。
        layout.setContentsMargins(11, 6, 11, 6)
        layout.setSpacing(2)
        heading = QHBoxLayout()
        heading.addWidget(_panel_title("任务说明", card), 1)
        self.usage_button = PushButton("使用说明", card)
        self.usage_button.setAccessibleName("任务使用说明")
        self.usage_button.clicked.connect(self._show_usage_detail)
        heading.addWidget(self.usage_button)
        self.detail_art = ArkyMascot(card, height=52, pose="reading")
        self.detail_art.setFixedWidth(52)
        heading.addWidget(self.detail_art)
        layout.addLayout(heading)
        self.detail_title = StrongBodyLabel("", card)
        layout.addWidget(self.detail_title)
        # 「这条路线在当前后端跑不了」放在**标题正下方**，不放到卡片最底下 ——
        # 说明正文现在写的是业务动作，读者看完才知道会被跳过就已经点过开始任务了。
        # 没有这行提示时整块隐藏，免得留一条空白把标题与正文撑开。
        self.pc_note = CaptionLabel("", card)
        self.pc_note.setWordWrap(True)
        self.pc_note.setVisible(False)
        layout.addWidget(self.pc_note)
        scroller = QScrollArea(card)
        scroller.setFrameShape(QFrame.NoFrame)
        scroller.setWidgetResizable(True)
        scroller.setStyleSheet("QScrollArea { background: transparent; }")
        scroller.viewport().setAutoFillBackground(False)
        self.detail_body = BodyLabel("", scroller)
        self.detail_body.setAutoFillBackground(False)
        self.detail_body.setWordWrap(True)
        self.detail_body.setAlignment(Qt.AlignTop)
        self.detail_body.setTextFormat(Qt.TextFormat.RichText)
        scroller.setWidget(self.detail_body)
        layout.addWidget(scroller, 1)
        return card

    def _build_action_bar(self) -> QGridLayout:
        bar = QGridLayout()
        bar.setContentsMargins(t.SPACE_MD, 6, t.SPACE_MD, 6)
        bar.setSpacing(t.SPACE_XS)
        followup = QHBoxLayout()
        followup.setSpacing(t.SPACE_XS)
        self.run_state_label = CaptionLabel("待执行", self)
        set_label_color(self.run_state_label, t.MUTED)
        followup.addWidget(self.run_state_label)
        followup.addSpacing(t.SPACE_MD)
        # 「完成后关机」是本次运行之后做什么，和「开始任务」放在一起，
        # 点开始前一眼能看见；不放进上面的环境卡（那张卡说的是怎么连游戏）。
        # 每组文字与开关相邻，开关自身表达状态，无需 On/Off 文案。
        shutdown_row = QHBoxLayout()
        shutdown_row.setSpacing(6)
        self.shutdown_switch = SwitchButton(self)
        self.shutdown_switch.setOnText("")
        self.shutdown_switch.setOffText("")
        self.shutdown_switch.setAccessibleName("完成后关机")
        self.shutdown_switch.setToolTip(
            "每日任务结束后执行自动关机（倒计时 "
            f"{SHUTDOWN_DELAY_SECONDS} 秒，期间可取消）。"
            "关机前会先让模拟器自己退出，退干净再关。"
            "主动执行「安全停止」时不触发。"
        )
        self.shutdown_switch.checkedChanged.connect(self._on_shutdown_toggled)
        shutdown_row.addWidget(BodyLabel("完成后关机", self))
        shutdown_row.addWidget(self.shutdown_switch)
        followup.addLayout(shutdown_row)
        followup.addSpacing(t.SPACE_LG)
        # 游戏提醒单行显示支线倒计时及月光免费状态。
        reminder_row = QHBoxLayout()
        reminder_row.setSpacing(6)
        self.reminder_switch = SwitchButton(self)
        self.reminder_switch.setOnText("")
        self.reminder_switch.setOffText("")
        self.reminder_switch.setAccessibleName("游戏提醒开关")
        self.reminder_switch.setToolTip(
            "开启后，任务结束会读取支线倒计时与月光剧场免费次数；"
            "同一账号 24 小时内只读取一次。关闭后整轮不再为此进入游戏。"
        )
        self.reminder_switch.checkedChanged.connect(self._on_reminder_toggled)
        reminder_row.addWidget(BodyLabel("提醒", self))
        reminder_row.addWidget(self.reminder_switch)
        self.reminder_label = _ReminderLabel(self)
        self.reminder_label.setAccessibleName("游戏提醒内容")
        reminder_row.addWidget(self.reminder_label)
        followup.addLayout(reminder_row)
        followup.addStretch(1)
        bar.addLayout(followup, 0, 0, 1, 2)
        bar.setColumnStretch(0, 1)
        buttons_widget = QWidget(self)
        buttons = QHBoxLayout(buttons_widget)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(t.SPACE_SM)
        # 排定关机之后才出现：给还在电脑前的用户一个明确的撤销入口，
        # 而不是让他去命令行记 shutdown /a。
        self.cancel_shutdown_button = PushButton("取消关机", self)
        self.cancel_shutdown_button.clicked.connect(self._on_cancel_shutdown_clicked)
        self.cancel_shutdown_button.setVisible(False)
        self.qqbot_button = PushButton("QQ 通知", self)
        self.qqbot_button.setAccessibleName("QQ 通知设置")
        self.qqbot_button.clicked.connect(self._on_qqbot_clicked)
        buttons.addWidget(self.qqbot_button)
        self.update_label = CaptionLabel("", buttons_widget)
        self.update_label.setOpenExternalLinks(True)
        self.update_label.hide()
        buttons.addWidget(self.update_label)
        self.update_button = PushButton("检查更新", buttons_widget)
        self.update_button.clicked.connect(self._open_update_dialog)
        buttons.addWidget(self.update_button)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_shutdown_button)
        self.stop_button = PushButton(brand.icon("stop"), "安全停止", self)
        self.stop_button.setProperty("pixelRole", "danger")
        self.stop_button.clicked.connect(self._on_stop_clicked)
        buttons.addWidget(self.stop_button)
        self.start_button = PrimaryPushButton(brand.icon("play"), "开始任务", self)
        self.start_button.clicked.connect(self._on_start_clicked)
        buttons.addWidget(self.start_button)
        bar.addWidget(buttons_widget, 1, 0, 1, 2)
        return bar

    def _build_log_page(self) -> None:
        page = QWidget(self)
        page.setObjectName("logView")
        self.log_page = page
        layout = self.logs_content_layout = QVBoxLayout(page)
        layout.setContentsMargins(17, 4, 17, 14)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(_icon_label("nav-logs", page, 24))
        heading.addWidget(TitleLabel("运行日志", page), 1)
        self.log_cancel_shutdown_button = PushButton("取消关机", page)
        self.log_cancel_shutdown_button.clicked.connect(self._on_cancel_shutdown_clicked)
        self.log_cancel_shutdown_button.hide()
        heading.addWidget(self.log_cancel_shutdown_button)
        self.log_stop_button = PushButton(brand.icon("stop"), "安全停止", page)
        self.log_stop_button.setProperty("pixelRole", "danger")
        self.log_stop_button.clicked.connect(self._on_stop_clicked)
        heading.addWidget(self.log_stop_button)
        layout.addLayout(heading)

        # ── 块一：结论带 ────────────────────────────────────────────────────
        # 结束后展示结论、原因与时间；进度条仅在运行中显示。
        status = self.verdict_panel = PixelPanel(page)
        status_layout = QHBoxLayout(status)
        status_layout.setContentsMargins(11, 7, 12, 7)
        self.result_mascot = ArkyMascot(status, height=58, animation=self.run_animation, pose="travel")
        self.result_mascot.setFixedWidth(60)
        status_layout.addWidget(self.result_mascot)
        status_text = QVBoxLayout()
        status_text.setSpacing(2)
        title_row = QHBoxLayout()
        self.run_title = SubtitleLabel("尚无运行结果", status)
        title_row.addWidget(self.run_title, 1)
        self.run_percent = _panel_title("0%", status)
        title_row.addWidget(self.run_percent)
        status_text.addLayout(title_row)
        self.run_title.setWordWrap(True)
        # 结论那一句原因：运行中不占位置，完结后由结果数据回填。
        self.run_reason = BodyLabel("", status)
        self.run_reason.setWordWrap(True)
        self.run_reason.hide()
        status_text.addWidget(self.run_reason)
        self.run_count = CaptionLabel("已处理 0 / 0 项", status)
        self.run_count.setWordWrap(True)
        self.run_count.setToolTip("按路线数计算")
        status_text.addWidget(self.run_count)
        self.run_progress_bar = QProgressBar(status)
        self.run_progress_bar.setRange(0, 100)
        self.run_progress_bar.setTextVisible(False)
        self.run_progress_bar.setFixedHeight(13)
        self.run_progress_bar.setAccessibleName("路线处理进度")
        status_text.addWidget(self.run_progress_bar)
        status_layout.addLayout(status_text, 1)
        self.export_button = QPushButton(brand.icon("export"), "导出环境诊断", status)
        self.export_button.setIconSize(QSize(18, 18))
        self.export_button.setMinimumWidth(136)
        self.export_button.clicked.connect(self._on_export_clicked)
        status_layout.addWidget(self.export_button, 0, Qt.AlignVCenter)
        layout.addWidget(status)

        # ── 块二：结果明细 ──────────────────────────────────────────────────
        # 每条路线单列状态、轮次、用时和原因；各状态统计之和等于本轮项数。
        self.result_card = PixelPanel(page)
        result_layout = QVBoxLayout(self.result_card)
        result_layout.setContentsMargins(11, 6, 11, 7)
        result_layout.setSpacing(6)
        result_heading = QHBoxLayout()
        self.result_title = _panel_title("本次运行结果", self.result_card)
        result_heading.addWidget(self.result_title, 1)
        self.run_meta = CaptionLabel("", self.result_card)
        self.run_meta.hide()
        result_heading.addWidget(self.run_meta)
        self.result_count = CaptionLabel("0/0 项", self.result_card)
        result_heading.addWidget(self.result_count)
        result_layout.addLayout(result_heading)
        self.result_metrics = BodyLabel("", self.result_card)
        self.result_metrics.setWordWrap(True)
        result_layout.addWidget(self.result_metrics)
        # 拆不出逐条结构时（旧存档、旧格式、词表对不上）才回落成整段文本。
        # 平时不出现，所以不需要固定高度 —— 真用得上的时候要能看清。
        self.result_scroll = QScrollArea(self.result_card)
        self.result_scroll.setFrameShape(QFrame.NoFrame)
        self.result_scroll.setWidgetResizable(True)
        self.result_scroll.setMaximumHeight(120)
        self.result_text = CaptionLabel("", self.result_scroll)
        self.result_text.setWordWrap(True)
        self.result_text.setAlignment(Qt.AlignTop)
        self.result_scroll.setWidget(self.result_text)
        self.result_scroll.hide()
        result_layout.addWidget(self.result_scroll)
        self.run_routes = self._list_widget(self.result_card)
        self.run_routes.setAccessibleName("本次路线进度")
        result_layout.addWidget(self.run_routes, 1)

        layout.addWidget(self.result_card, 1)

        # ── 块三：实时日志（可收起）─────────────────────────────────────────
        # 日志默认展开，固定占用约三分之一页高，内容在卡片内滚动。
        log_card = self.live_log_card = PixelPanel(page)
        log_layout = self.log_content_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(11, 8, 11, 8)
        row = QHBoxLayout()
        row.addWidget(_panel_title("实时日志", log_card))
        self.log_caption = CaptionLabel("· 最近记录 / 可滚动", log_card)
        row.addWidget(self.log_caption, 1)
        self.log_clear_button = PushButton("清空显示", log_card)
        row.addWidget(self.log_clear_button)
        self.log_toggle_button = PushButton("收起", log_card)
        self.log_toggle_button.clicked.connect(
            lambda: self._set_log_expanded(not self._log_expanded)
        )
        row.addWidget(self.log_toggle_button)
        log_layout.addLayout(row)
        self.log_text = QPlainTextEdit(log_card)
        self.log_text.setReadOnly(True)
        self.log_text.document().setMaximumBlockCount(2000)
        self.log_clear_button.clicked.connect(self.log_text.clear)
        log_layout.addWidget(self.log_text, 1)
        layout.addWidget(log_card, 1)
        self.addSubInterface(page, brand.icon("nav-logs"), "运行日志", isTransparent=True)

    def _build_tools_page(self) -> None:
        """实用工具入口：独立于游戏路线，位于运行日志之后。"""
        page = QWidget(self)
        page.setObjectName("toolsView")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(t.SPACE_LG, t.SPACE_MD, t.SPACE_LG, t.SPACE_MD)
        layout.setSpacing(t.SPACE_MD)
        layout.addWidget(TitleLabel("实用工具", page))
        grid = QGridLayout()
        grid.setSpacing(t.SPACE_MD)
        card = PixelPanel(page)
        card.setFixedHeight(112)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(t.SPACE_MD, t.SPACE_MD, t.SPACE_MD, t.SPACE_MD)
        launch = PushButton(brand.icon("crosshair"), "固定点连点器", card)
        launch.clicked.connect(self._open_autoclicker)
        card_layout.addWidget(launch)
        description = CaptionLabel("绑定所选游戏客户端，按固定游戏坐标后台连点。", card)
        description.setWordWrap(True)
        card_layout.addWidget(description)
        grid.addWidget(card, 0, 0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch(1)
        self._autoclicker_dialog = None
        self.addSubInterface(page, brand.icon("nav-tools"), "实用工具", isTransparent=True)

    def _open_autoclicker(self) -> None:
        if self._autoclicker_dialog is None:
            from auto_game_unified.desktop_qt.autoclicker import AutoClickerDialog
            self._autoclicker_dialog = AutoClickerDialog(
                clicker=self.autoclicker, busy_reason=self._autoclick_block_reason,
                bind_target=self._bind_autoclick_target, parent=self,
            )
        self._autoclicker_dialog.show()
        self._autoclicker_dialog.raise_()
        self._autoclicker_dialog.activateWindow()

    def _bind_autoclick_target(self):
        """Use the exact environment admitted by the existing desktop check."""
        from auto_game_unified.core.autoclicker import FixedPointBinding
        from auto_game_unified.core.window import Epic7Window

        report = self.controller.preflight_report
        backend = self.controller.selected_backend
        if report is None or not report.can_start:
            raise RuntimeError("所选游戏环境尚未通过任务中心检测")
        if backend == "pc":
            binding = self._pc_window_for_check().bind_fixed_point()
        else:
            connection = report.adb_connection
            if connection is None or not connection.serial:
                raise RuntimeError("未确认所选模拟器实例，需重新检测环境")
            binding = Epic7Window(connection=connection).bind_fixed_point()

        def dispatch(point, check_stop):
            def verify():
                check_stop()
                if self.controller.selected_backend != backend or self.controller.preflight_report is not report:
                    raise RuntimeError("所选游戏环境已变化，需重新拾取位置")
                reason = self._autoclick_block_reason()
                if reason:
                    raise RuntimeError(reason)

            verify()
            binding.dispatch(point, verify)

        return FixedPointBinding(binding.description, binding.pixels, dispatch)

    def _autoclick_block_reason(self) -> str | None:
        """现在能不能开连点器：不能就返回一句人话，能就返回 ``None``。

        ⚠️ 两套点击同时发会互相干扰 —— 每日任务的点击是「认画面 → 点这一个点」，
        中间被连点器抢走鼠标就会点到别的地方。宁可直接拒绝，也不要「大概能跑」。
        """
        if self.worker.running or self.worker.finalizing:
            return "每日任务正在运行或收尾，先等任务结束再开连点器。"
        if self._checking:
            return "环境检测或启动复检期间，连点器暂不可用。"
        return None

    def _build_about_page(self) -> None:
        scroll = QScrollArea(self)
        scroll.setObjectName("aboutView")
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        page = QWidget()
        scroll.setWidget(page)
        layout = self.about_content_layout = QVBoxLayout(page)
        layout.setContentsMargins(17, 4, 17, 14)
        layout.setSpacing(10)
        layout.addWidget(TitleLabel("关于亚卡助手", page))
        identity = PixelPanel(page)
        identity_layout = QHBoxLayout(identity)
        identity_layout.setContentsMargins(13, 6, 13, 6)
        identity_layout.setSpacing(12)
        logo = QLabel(identity)
        logo.setPixmap(brand.logo_pixmap(64, device_pixel_ratio=logo.devicePixelRatioF()))
        logo.setFixedSize(64, 64)
        logo.setScaledContents(False)
        logo.setAccessibleName("亚卡助手 Logo")
        identity_layout.addWidget(logo, 0, Qt.AlignVCenter)
        info = QVBoxLayout()
        info.addWidget(TitleLabel(brand.APP_NAME, identity))
        info.addWidget(BodyLabel(brand.APP_SUBTITLE, identity))
        info.addWidget(CaptionLabel(f"版本：{PRODUCT_VERSION}", identity))
        build = current_build_identity(PRODUCT_VERSION)
        build_id = build["build_id"] or "未知"
        commit = build["source_commit"] or "未验证"
        info.addWidget(CaptionLabel(f"构建：{build_id[:12]} · 源码：{commit[:12]}", identity))
        slogan = BodyLabel("让重复的日常交给亚卡，把游戏的乐趣留给自己。", identity)
        slogan.setWordWrap(True)
        info.addWidget(slogan)
        identity_layout.addLayout(info, 1)
        layout.addWidget(identity)
        project = PixelPanel(page)
        project_layout = QVBoxLayout(project)
        project_layout.setContentsMargins(13, 10, 13, 10)
        project_layout.addWidget(_panel_title("项目介绍", project))
        about = BodyLabel(
            "亚卡助手是一款免费开源的《第七史诗》自动化助手，支持 PC 客户端与安卓模拟器，"
            "帮助玩家轻松完成日常任务、资源获取、剧情推进及重复养成操作。",
            project,
        )
        about.setWordWrap(True)
        project_layout.addWidget(about)

        project_layout.addWidget(_panel_title("交流与反馈", project))
        group_number = "173919378"
        group_row = QHBoxLayout()
        group_row.addWidget(StrongBodyLabel(f"亚卡助手 QQ 交流群：{group_number}", project))
        copy_button = PushButton("复制群号", project)
        copy_button.clicked.connect(lambda: self._copy_qq_group(group_number))
        group_row.addWidget(copy_button)
        group_row.addStretch(1)
        project_layout.addLayout(group_row)
        feedback = BodyLabel("欢迎交流游戏心得、反馈使用问题及提出功能建议。", project)
        feedback.setWordWrap(True)
        project_layout.addWidget(feedback)

        project_layout.addWidget(_panel_title("相关链接", project))
        project_layout.addWidget(self._about_links(project, (
            ("GitHub 开源项目", ""),
            ("版本发布与下载", "/releases"),
            ("PC 端使用手册", "https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f"),
            ("模拟器端使用手册", "https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc"),
            ("QQ 通知配置教程", "/blob/main/docs/QQ_NOTIFICATION.md"),
        )))
        project_layout.addWidget(_panel_title("开源与声明", project))
        license_note = BodyLabel(
            "本项目原创代码采用 MIT 开源许可，为非官方社区工具，与游戏开发商及发行商无关。"
            "游戏角色及相关素材的权利归原权利人所有。",
            project,
        )
        license_note.setWordWrap(True)
        project_layout.addWidget(license_note)
        telemetry_note = BodyLabel(
            "为持续优化亚卡助手，我们会以匿名方式统计任务使用情况及运行结果，不收集游戏账号或个人身份信息。",
            project,
        )
        telemetry_note.setWordWrap(True)
        project_layout.addWidget(telemetry_note)
        project_layout.addWidget(self._about_links(project, (
            ("开源协议", "/blob/main/LICENSE"),
            ("素材声明", "/blob/main/NOTICE.md"),
            ("隐私与安全", "/blob/main/SECURITY.md"),
        )))
        row = QHBoxLayout()
        self.consent_button = PushButton("重新查看使用须知", page)
        self.consent_button.clicked.connect(self._show_consent)
        row.addWidget(self.consent_button)
        row.addStretch(1)
        project_layout.addLayout(row)
        project_layout.addWidget(CaptionLabel("感谢每一位使用、反馈和参与开发的玩家。", project))
        layout.addWidget(project)
        layout.addStretch(1)
        self.addSubInterface(
            scroll, brand.icon("nav-about"), "关于", NavigationItemPosition.BOTTOM,
            isTransparent=True,
        )

    @staticmethod
    def _about_links(parent: QWidget, links: tuple[tuple[str, str], ...]) -> CaptionLabel:
        repo = "https://github.com/Kangkangnice/epic7-arky-assistant"
        label = CaptionLabel("　".join(
            f'<a style="color:#a6d9ff" href="{path if path.startswith("https://") else repo + path}">'
            f'{title}</a>'
            for title, path in links
        ), parent)
        label.setWordWrap(True)
        label.setOpenExternalLinks(True)
        return label

    def _copy_qq_group(self, group_number: str) -> None:
        QApplication.clipboard().setText(group_number)
        self._notify("success", "群号已复制", "")

    def _show_consent(self) -> None:
        """重看条款。**已经同意过的只是重看，不因为这次点了「暂不使用」而收回。**"""
        if prompt_consent(self):
            self._accept_consent()

    # ── 状态同步 ────────────────────────────────────────────────────────────

    def _sync_from_controller(self) -> None:
        """把 controller 的真相一次性画回控件（阻塞信号，避免 setChecked 反向触发）。"""
        self._suspend_events = True
        try:
            selection = self.controller.selection
            backend = self.controller.selected_backend
            for mode, box in self._route_checks.items():
                self._set_route_order(mode)
                box.setChecked(mode in selection)
            for group, box in self._group_checks.items():
                routes = routes_in_group(group, backend)
                # 已结束的活动仍留在列表里说明历史，但不参与分母与整组勾选；
                # 外服模拟器上仅国服提供的路线同样不参与。
                selectable = tuple(
                    route
                    for route in routes
                    if route.selectable and self.controller.region_allows(route.mode)
                )
                selected = sum(route.mode in selection for route in selectable)
                self.route_tabs.widget(group).setText(
                    f"{group} {selected}/{len(selectable)}"
                )
                box.setChecked(bool(selectable) and selected == len(selectable))
            for mode, spin in self._route_spins.items():
                spin.setValue(self.controller.cycles[mode])
            self._refresh_backend_label()
            if self._detail_usage:
                self._show_usage_detail()
            elif self._detail_mode is not None:
                route = route_by_name(self._detail_mode)
                if route.visible_on(backend):
                    self._update_pc_note(route.mode)
                else:
                    self._show_group_detail(route.group)
            elif self._detail_group is not None:
                self._show_group_detail(self._detail_group)
            self._refresh_plan()
            self._refresh_reminder()
            self._reflow_routes()
            self._refresh_actions()
        finally:
            self._suspend_events = False

    def _refresh_actions(self) -> None:
        running = self.worker.running
        self.start_button.setEnabled(
            self.controller.can_start
            and self.controller.ready
            and not self._checking
            and not self._close_after_report
            and self.consented
        )
        can_stop = running and self.floating.outcome != "stopping"
        self.stop_button.setEnabled(can_stop)
        self.log_stop_button.setEnabled(can_stop)
        # 完结后把这颗红色按钮从标题栏撤掉：留着只能点（实为灰）的「安全停止」，
        # 等于让读者先去找它、再去读日志。
        self.log_stop_button.setVisible(running)
        self._refresh_diagnostic_button()
        self.restore_border_button.setVisible(not self._checking and self._can_restore_border())
        self.restore_border_button.setEnabled(not running and not self._checking)
        self.check_button.setEnabled(not running and not self._checking)
        editable = not running and not self._checking
        # 运行期间锁定本次选择与次数。
        self.shutdown_switch.setEnabled(editable)
        self.clear_plan_button.setEnabled(editable and bool(self.controller.selection))
        for mode, box in self._route_checks.items():
            route = route_by_name(mode)
            enabled = (
                editable
                and route.selectable
                and self.controller.region_allows(mode)
            )
            box.setEnabled(enabled)
            box.setToolTip(
                ""
                if enabled
                else (route.disabled_hint or self.controller.route_note(mode))
            )
        for box in self._group_checks.values():
            box.setEnabled(editable)
        for mode, spin in self._route_spins.items():
            spin.setEnabled(
                editable
                and route_by_name(mode).selectable
                and self.controller.region_allows(mode)
            )
        for mode, button in self._route_option_buttons.items():
            button.setEnabled(
                editable
                and route_by_name(mode).selectable
                and self.controller.region_allows(mode)
            )
        self.run_state_label.setText(f"状态：{'进行中' if running else '待执行'}")
        self.run_state_label.setToolTip("按勾选顺序执行")
        set_label_color(self.run_state_label, t.INFO if running else t.MUTED)

    def _refresh_plan(self) -> None:
        plan = self.controller.plan()
        try:
            runnable, skipped = self.controller.resolve_plan() if plan else ((), ())
        except RuntimeError:
            runnable, skipped = (), tuple(mode for mode, _ in plan)
        self.selection_summary.setText(f"已选 {len(plan)} 项" + (f" · 跳过 {len(skipped)}" if skipped else ""))
        self.selection_summary.setToolTip(
            f"已选 {len(plan)} 项 · 可执行 {len(runnable)} · 跳过 {len(skipped)}"
        )

    def _clear_plan(self) -> None:
        if self.worker.running or self._checking:
            return
        for mode in tuple(self.controller.selection):
            self.controller.toggle(mode, False)
        self._sync_from_controller()
        self._save_session()

    def _render_run(self) -> None:
        progress = self.floating.progress
        done, total = progress.processed_count, progress.total_count
        outcome = self.floating.outcome
        finished = outcome not in {"idle", "running", "stopping"}
        if total:
            self.run_title.setText(self.floating.status_text)
        elif not self._detail_rows:
            # 首屏还原了上次结果时不覆盖标题 —— 那行是存档里的结论，不是「尚无结果」。
            self.run_title.setText("尚无运行结果")
        # 每个显示状态均有显式前景色；不改变业务结论映射。
        default_color = t.WARNING if outcome == "stopping" else t.INFO if outcome == "running" else t.INK
        set_label_color(self.run_title, _VERDICT_COLORS.get(outcome, default_color))
        self.run_count.setText(f"已处理 {done} / {total} 项" if total else "")
        # 运行结束后仅由结果卡展示统计，避免未收到汇总时出现两套计数。
        self.run_count.setVisible(bool(total) and not finished)
        percent = round(100 * done / total) if total else 0
        self.run_progress_bar.setValue(percent)
        # 完结后进度条与百分比一起撤掉：停在一半的进度条等于在说「还没跑完」。
        self.run_progress_bar.setVisible(bool(total) and not finished)
        self.run_percent.setText(f"{percent}%")
        self.run_percent.setVisible(bool(total) and not finished)
        self.result_count.setText(f"已处理 {done} / {total} 项" if total else "")
        self.result_count.setToolTip("按路线数计算；未执行的路线不计入已处理")
        # 运行中只在结论带上显示这个数（挨着进度条），结果卡右侧留白；
        # 完结后结论带收起来，这里再补上「十项里处理了几项」。
        self.result_count.setVisible(finished and bool(total))
        rows = self._compose_rows()
        self.result_metrics.setText(_metrics_html(rows))
        if rows != self._shown_rows:
            self.run_routes.clear()
            for row in rows:
                self._append_run_result(row)
            self._shown_rows = rows
            QTimer.singleShot(0, self._fit_run_rows)
        self._refresh_actions()

    def _compose_rows(self) -> tuple[_ResultRow, ...]:
        """结果卡的行：本轮跑过就用进度，首屏还原时用存档里的逐条明细。

        两种来源先变成同一种 ``_ResultRow`` 再交给渲染，序号与配色只有一处实现。
        """
        items = tuple(
            replace(item, status="stopped")
            if self.floating.outcome == "stopped"
            and item.mode == self._stopped_route
            and item.status in {"running", "pending", "awaiting_confirmation"}
            else item
            for item in self.floating.progress.result_items
        )
        if items:
            rows = []
            for index, item in enumerate(items, 1):
                route = route_by_name(item.mode)
                detail = self._detail_by_label.get(route.label)
                state = "skipped" if self.floating.progress.finished and item.status == "pending" else item.status
                status = detail.status if detail else _ROW_WORDS.get(state, "待执行")
                rows.append(
                    _ResultRow(
                        index=index,
                        label=route.display_label,
                        status=status,
                        tone=_WORD_TONES.get(status, "muted"),
                        meta=detail.meta if detail else "",
                        note=detail.note if detail else "",
                        reason=detail.reason if detail else "",
                        text=detail.text if detail else "",
                        mode=item.mode,
                    )
                )
            return tuple(rows)
        return tuple(
            _ResultRow(
                index=index,
                label=line.label,
                status=line.status,
                tone=_WORD_TONES.get(line.status, "muted"),
                meta=line.meta,
                note=line.note,
                reason=line.reason,
                text=line.text,
            )
            for index, line in enumerate(self._detail_rows, 1)
        )

    def _append_run_result(self, row: _ResultRow) -> None:
        color = _TONE_COLORS[row.tone]
        failure = row.tone == "danger"
        widget = QWidget(self.run_routes)
        widget.setObjectName("routeResult")
        widget.setAttribute(Qt.WA_StyledBackground)
        widget.setStyleSheet(
            "QWidget#routeResult { background: %s; border-left: %s;"
            " border-bottom: 1px solid #416183; }"
            % ("#3a2a35" if failure else "#142940", f"2px solid {color}" if failure else "0")
        )
        # 用网格而不是横排：状态列与轮次/用时列各自定宽右对齐，十行一起扫的时候
        # 数字落在同一竖线上。横排（QHBoxLayout）里 trailing 控件随文字宽度浮动，
        # 「完成 2/2 轮」和「待执行」会一左一右，看着就是「杂」。
        grid = QGridLayout(widget)
        grid.setContentsMargins(8, 2, 8, 3)
        grid.setHorizontalSpacing(7)
        grid.setVerticalSpacing(1)
        order = CaptionLabel(f"{row.index:02}", widget)
        order.setFixedWidth(22)
        grid.addWidget(order, 0, 0)
        column = 1
        if row.mode:
            grid.addWidget(_icon_label(row.mode, widget, 22), 0, column)
            column += 1
        grid.addWidget(_icon_label(_TONE_ICONS[row.tone], widget, 15), 0, column)
        column += 1
        name = BodyLabel(row.label, widget)
        if row.tone == "muted":
            name.setStyleSheet(f"color: {_TONE_COLORS['muted']};")
        grid.addWidget(name, 0, column)
        grid.setColumnStretch(column, 1)
        column += 1
        status = CaptionLabel(row.status, widget)
        status.setStyleSheet(f"color: {color};")
        status.setMinimumWidth(78)
        status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        grid.addWidget(status, 0, column)
        column += 1
        # 轮次与用时只放能对成列的短字段（解析时已经把成句的说明分到第二行）。
        meta = CaptionLabel(row.meta, widget)
        meta.setStyleSheet(f"color: {_TONE_COLORS['info']};")
        meta.setMinimumWidth(132)
        meta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        grid.addWidget(meta, 0, column)
        if row.full_text:
            sub = CaptionLabel(row.full_text, widget)
            sub.setObjectName("routeResultDetail")
            sub.setWordWrap(True)
            # 与名称左边缘对齐：有路线图标时是 88px，还原存档的行没有图标，是 59px。
            sub.setContentsMargins(80 if row.mode else 51, 0, 0, 0)
            sub.setStyleSheet(
                f"color: {color};" if row.tone in {"danger", "warning"} else f"color: {_TONE_COLORS['info']};"
            )
            grid.addWidget(sub, 1, 0, 1, column + 1)
        entry = QListWidgetItem(f"{row.index:02}   {row.label}   ·   {row.status}")
        entry.setToolTip(" ".join(filter(None, (row.meta, row.full_text))))
        entry.setSizeHint(QSize(0, 48 if row.full_text else 31))
        self.run_routes.addItem(entry)
        self.run_routes.setItemWidget(entry, widget)

    def _fit_run_rows(self) -> None:
        """结果卡按可用宽度展开内容，不因换行漏掉产出或停止原因。"""
        viewport = self.run_routes.viewport()
        width = max(120, viewport.width() - 30)  # 留出行边距和滚动条。
        for index in range(self.run_routes.count()):
            item = self.run_routes.item(index)
            row = self.run_routes.itemWidget(item)
            detail = row.findChild(CaptionLabel, "routeResultDetail") if row else None
            if detail is not None:
                height = max(48, 32 + detail.heightForWidth(width))
                if item.sizeHint().height() != height:
                    item.setSizeHint(QSize(0, height))

    # ── 使用须知 / 版本检查 ─────────────────────────────────────────────────

    def _ensure_consent(self) -> bool:
        """在主窗口显示前确认首次启动或改版后的使用须知。"""
        if self.consented:
            return True
        if not prompt_consent(None):
            return False
        self._accept_consent()
        return True

    def _accept_consent(self) -> None:
        if self.consented:
            return
        self.consented = True
        if not record_consent(self.data_root):
            # 落盘失败**照样放行**：用户刚刚确实点了同意，写不进去是这个目录的问题。
            message = f"无法写入 {self.data_root}，下次启动时将再次显示使用须知。"
            self._append_log(f"确认记录未保存：{message}")
            self._notify("warning", "确认记录未保存", message)
        self._refresh_actions()

    def _open_update_dialog(self) -> None:
        if os.environ.get(DISABLE_ENV, "").strip() not in ("", "0", "false", "False"):
            self._notify("warning", "版本查询已关闭", "当前环境禁用了联网更新。")
            return
        reason = blocked_reason(
            checking=self._checking,
            worker_running=self.worker.running,
            autoclicker_running=self.autoclicker.running,
            shutdown_scheduled=self.shutdown.scheduled,
            shutdown_waiting=(
                self._shutdown_wait_timer is not None
                and self._shutdown_wait_timer.isActive()
            ),
        )
        if reason is not None:
            self._notify("warning", "暂不能更新", reason)
            return
        dialog = UpdateDialog(self, PRODUCT_VERSION, self.data_root)
        if dialog.exec() and dialog.work is not None:
            # Modal lifetime prevents normal UI task starts; recheck before handoff.
            reason = blocked_reason(
                checking=self._checking,
                worker_running=self.worker.running,
                autoclicker_running=self.autoclicker.running,
                shutdown_scheduled=self.shutdown.scheduled,
                shutdown_waiting=(
                    self._shutdown_wait_timer is not None
                    and self._shutdown_wait_timer.isActive()
                ),
            )
            if reason is not None:
                self._notify("warning", "暂不能更新", f"{reason}原程序未修改。")
                return
            try:
                self._save_session()
                start_helper(dialog.work)
            except Exception as error:
                self._notify("error", "无法启动更新器", str(error))
                return
            if self.close():
                QApplication.quit()

    def _start_update_check(self) -> None:
        """后台问一次有没有新版。**查不到什么都不做** —— 不报错、不弹窗。"""

        def job() -> None:
            try:
                info = check_for_update(PRODUCT_VERSION, self.data_root)
            except Exception:  # noqa: BLE001 —— 版本检查失败不该影响任何别的事
                info = None
            self._bridge.update_done.emit(info)

        threading.Thread(
            target=job, name="epic7-qt-update-check", daemon=True
        ).start()

    def _on_update_done(self, info: object) -> None:
        """有新版在底栏显示短链接，不改变环境栏或任务清单的高度。"""
        if info is None:
            return
        self._update_info = info
        self.update_button.setText("查看并更新")
        self.update_label.setText(f'<a href="{info.url}">发现新版</a>')
        self.update_label.setToolTip(f"发现新版本 {info.latest}（当前 {info.current}），点击查看更新说明")
        self.update_label.setVisible(True)
        self._append_log(f"发现新版本 {info.latest}（当前 {info.current}）：{info.url}")

    # ── 用户操作 ────────────────────────────────────────────────────────────

    def _on_route_toggled(self, mode: str, checked: bool) -> None:
        if self._suspend_events:
            return
        try:
            self.controller.toggle(mode, checked)
        except Exception as error:
            self._notify("error", "无法修改任务", str(error))
        self._sync_from_controller()
        self._save_session()

    def _on_group_toggled(self, group: str, checked: bool) -> None:
        if self._suspend_events:
            return
        try:
            if checked:
                self.controller.select_group(group)
            else:
                self.controller.clear_group(group)
        except Exception as error:
            self._notify("error", "无法全选", str(error))
        self._show_group_detail(group)
        self._sync_from_controller()
        self._save_session()

    def _on_cycles_changed(self, mode: str, value: int) -> None:
        if self._suspend_events:
            return
        try:
            self.controller.set_cycles(mode, value)
        except Exception as error:
            self._notify("error", "运行次数无效", str(error))
            self._sync_from_controller()
            return
        self._set_route_order(mode)
        self._refresh_plan()
        self._save_session()

    def _on_route_options_clicked(self, mode: str) -> None:
        """打开单条路线的设置；保存时由 controller 清洗并写入会话存档。"""

        def save(target: str, values: dict[str, object]) -> None:
            try:
                self.controller.set_options(target, values)
            except Exception as error:
                self._notify("error", "无法保存设置", str(error))
                return
            self._save_session()

        RouteOptionsDialog(
            self,
            mode,
            route_by_name(mode).display_label,
            self.controller.options[mode],
            save,
        ).exec()

    def _refresh_backend_label(self) -> None:
        report = self.controller.preflight_report
        self.backend_label.setText(
            BACKEND_LABELS[self.controller.selected_backend]
            if report is not None and report.can_start else "自动识别"
        )
        self.hint_label.setToolTip(
            STARTUP_HINTS.get(self.controller.selected_backend, "")
            if report is not None else
            "启动游戏后检测环境。检测到两个运行环境时，再选择本次运行环境。"
        )

    def _acquire_pc_session(self) -> None:
        """Retry only on startup or an explicit new environment check."""
        if self._pc_ownership is not None or sys.platform != "win32":
            return
        ownership = None
        try:
            ownership = WindowSession.open_desktop(self.data_root)
            configure_desktop_session(ownership)
        except Exception as error:
            if ownership is not None:
                ownership.close()
            self._pc_session_error = str(error)
            return
        self._pc_ownership = ownership
        self._pc_session_error = None
        if ownership is not None:
            try:
                Epic7PcWindow().restore_desktop_window()
            except Exception as error:
                self._append_log(f"上次游戏窗口未恢复：{error}")

    def _release_pc_session(self) -> None:
        ownership = self._pc_ownership
        if ownership is not None:
            if current_session() is ownership:
                configure_desktop_session(None)
            ownership.close()
            self._pc_ownership = None

    def _pc_window_for_check(self) -> Epic7PcWindow:
        if self._pc_session_error is not None:
            raise RuntimeError(self._pc_session_error)
        return Epic7PcWindow()

    def _can_restore_border(self) -> bool:
        if self.controller.selected_backend != "pc":
            return False
        try:
            return self._pc_window_for_check().can_restore_fitted_window()
        except Exception:
            return False

    def _on_restore_border_clicked(self) -> None:
        if self._checking or self.worker.running:
            return
        try:
            self._pc_window_for_check().restore_desktop_window()
        except Exception as error:
            self._append_log(f"恢复窗口边框失败：{error}")
            self._notify("error", "恢复窗口边框失败", str(error))
            self._refresh_actions()
            return
        self.controller.clear_preflight()
        self._refresh_backend_label()
        self._append_log("窗口边框已恢复，游戏回到带标题栏的普通窗口。")
        self._set_environment_status("pending", "等待环境检测")
        self._notify("success", "窗口边框已恢复", "请重新检测环境。")
        self._refresh_actions()

    def _on_check_clicked(self) -> None:
        if self._checking or self.worker.running:
            return
        if self.autoclicker.running:
            self._notify("warning", "连点器正在运行", "先停止连点器，再检测环境。")
            return
        if self._pc_session_error is not None:
            self._acquire_pc_session()
        self._checking = True
        self.controller.clear_preflight()
        self._refresh_backend_label()
        self._set_environment_status("running", "正在检测游戏环境……")
        self._log_preflight("环境检测开始")
        self._refresh_actions()
        connection = self.controller.adb_connection

        def job() -> None:
            try:
                result: object = discover_environment_targets(
                    self.data_root, connection, pc_window_factory=self._pc_window_for_check,
                )
            except Exception as error:  # noqa: BLE001 —— 报进界面，不让线程静默死掉
                result = error
            self._bridge.discovery_done.emit(result)

        threading.Thread(target=job, name="epic7-qt-environment-discovery", daemon=True).start()

    def _choose_environment(self, candidates: tuple[EnvironmentCandidate, ...]) -> EnvironmentCandidate | None:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("选择运行环境")
        dialog.setText("已检测到 PC 客户端和安卓模拟器，请选择本次运行环境。")
        buttons = {
            dialog.addButton(BACKEND_LABELS[item.backend], QMessageBox.ButtonRole.AcceptRole): item
            for item in candidates
        }
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        cancel.setText("取消")
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return buttons.get(dialog.clickedButton())

    def _on_discovery_done(self, result: object) -> None:
        if self._close_after_check or isinstance(result, Exception):
            self._on_check_done(result)
            return
        candidates = tuple(result)
        preferred = self.controller.selected_backend
        # 同一端存在多个合法目标时保持原有关闭额外实例的安全边界。
        conflict = next(
            (item for item in candidates if item.report.error_code == "ENV-GAME-003"),
            None,
        )
        if conflict is not None:
            self._on_check_done((conflict.backend, conflict.report))
            return
        available = tuple(item for item in candidates if item.available)
        if not available:
            failure = next((item for item in candidates if item.backend == preferred), None)
            failure = failure or next(iter(candidates), None)
            if failure is None:
                self._on_check_done(RuntimeError("未检测到可用的游戏环境"))
                return
            messages = [failure.report.message]
            for item in candidates:
                if item is failure:
                    continue
                report = item.report
                summary = f"另测{BACKEND_LABELS[item.backend]}失败 [{report.error_code or 'ENV-UNKNOWN'}] {report.message}"
                if report.detection_id:
                    summary += f"（检测编号={report.detection_id}）"
                messages.append(summary)
            report = replace(failure.report, message=" ".join(messages))
            self._on_check_done((failure.backend, report))
            return
        candidate = available[0] if len(available) == 1 else self._choose_environment(available)
        if self._close_after_check:
            self._on_check_done(None)
            return
        if candidate is None:
            self._checking = False
            self.controller.clear_preflight()
            self._set_environment_status("pending", "等待环境检测")
            self._append_log("已取消运行环境选择。")
            self._sync_from_controller()
            return
        input_mode = self.controller.pc_input_mode if preferred == "pc" else PC_INPUT_BACKGROUND

        def job() -> None:
            try:
                report = verify_environment_target(
                    self.data_root, candidate, pc_input_mode=input_mode, pc_manual_check=True,
                )
            except Exception as error:  # noqa: BLE001 —— 报进界面，不让线程静默死掉
                report = PreflightReport(
                    PreflightStatus.BLOCK, str(error), error_code="ENV-UNKNOWN",
                )
            self._bridge.check_done.emit((candidate.backend, report))

        threading.Thread(target=job, name="epic7-qt-preflight", daemon=True).start()

    def _on_check_done(self, result: object) -> None:
        self._checking = False
        if self._close_after_check:
            self.close()
            return
        if isinstance(result, tuple):
            backend, result = result
            if backend != self.controller.selected_backend:
                self.controller.select_backend(backend)
                if backend == "pc":
                    self.controller.pc_input_mode = PC_INPUT_BACKGROUND
                self._append_log(f"已自动切换到{BACKEND_LABELS[backend]}。")
        if isinstance(result, Exception):
            result = PreflightReport(PreflightStatus.BLOCK, str(result), error_code="ENV-UNKNOWN")
        self._show_preflight_result(result)
        self._sync_from_controller()
        if result.can_start:
            self._save_session()

    def _show_preflight_result(self, result: PreflightReport, *, recheck: bool = False) -> None:
        self.controller.apply_preflight(result)
        telemetry_poc.environment_result(
            self.data_root, PRODUCT_VERSION, self.controller.selected_backend,
            passed=result.can_start, error_code=result.error_code, brand=result.brand, recheck=recheck,
            pc_client=result.pc_client, server_group=result.emulator_region or "",
        )
        self._refresh_backend_label()
        stage = "运行环境复检" if recheck else "环境检测"
        self._log_preflight(f"{stage}{result.status.value}：{result.message}")
        if result.detection_id:
            self._log_preflight(f"检测编号={result.detection_id} 错误码={result.error_code or '无'}")
            for line in environment_log_lines(self.data_root, self.controller.selected_backend,
                                              result.detection_id):
                self._log_preflight(line)
        if not result.can_start:
            # A newer environment failure takes priority over the previous task report.
            self._clear_run_report_for_preflight()
            self._set_log_expanded(True)
            hint = preflight_failure_hint(
                result.message, recheck=recheck, error_code=result.error_code, brand=result.brand,
                events=environment_trace_events(self.data_root, self.controller.selected_backend, result.detection_id),
            )
            if result.error_code:
                hint = f"[{result.error_code}] {hint}"
            self._log_preflight(f"处理建议：{hint}")
            self._set_environment_status("error", f"{stage}失败", hint)
            self._notify("error", f"{stage}失败", hint)
        elif result.warning:
            self._log_preflight(result.warning)
            hint = preflight_failure_hint(result.warning)
            self._set_environment_status("warning", "环境检测通过，有警告", hint)
            if not recheck:
                self._notify("warning", "环境检测警告", hint)
        else:
            self._set_environment_status("check", "环境检测通过")
            if not recheck:
                self._notify("success", "环境检测通过", "")

    def _set_environment_status(self, icon: str, text: str, hint: str = "") -> None:
        self.status_icon.setPixmap(
            brand.icon_pixmap(icon, 16, device_pixel_ratio=self.status_icon.devicePixelRatioF())
        )
        self.status_label.setText(text)
        self.status_label.setToolTip(hint or text)
        set_label_color(self.status_label, {
            "error": t.DANGER_TEXT, "warning": t.WARNING, "check": t.SUCCESS,
        }.get(icon, t.INK))

    def _on_start_clicked(self) -> None:
        if self._checking or self._close_after_report or self.worker.running:
            return
        # 正在请模拟器退出：这时开跑会跟它抢，而且模拟器马上就要没了。
        # 拦在这里、并且**不撤销**等待流程，让它按自己的节奏收尾。
        if (
            self._shutdown_wait_timer is not None
            and self._shutdown_wait_timer.isActive()
        ):
            self._append_log("正在关闭模拟器，等它退出后再开始新任务。")
            self._notify(
                "warning",
                "正在关闭模拟器",
                "等模拟器退出后再开始新任务，否则两边会互相干扰。",
            )
            return
        # 人已经在点「开始任务」了 ⇒ 先把上一轮排定的关机撤掉，否则跑到一半电脑会关。
        # 放在最前面：后面任何一步不通过（没勾路线、复检失败）也照样撤销 ——
        # 只要有人坐在这儿操作，就不该倒计时关机。跑完仍按开关重新排定。
        if not self._cancel_shutdown():
            self._notify("error", "无法开始任务", "已排定自动关机。取消后可开始任务。")
            return
        if self.autoclicker.running:
            self._notify(
                "warning",
                "连点器正在运行",
                "先到「实用工具」里停止连点，再开始任务 —— 两套点击同时发会互相干扰。",
            )
            return
        if not self.consented:
            # 按钮本来就该是灰的（见 _refresh_actions）。走到这里只可能是
            # 事件顺序异常，仍然守住这条线。
            self._notify("warning", "使用须知", "需先阅读并同意《使用须知》后方可执行。")
            return
        if not self.controller.can_start:
            self._notify("warning", "尚未执行环境检测", "需先执行环境检测。")
            return
        plan = self.controller.plan()
        if not plan:
            self._notify("warning", "未选择路线", "至少选择一项后方可执行。")
            return
        self._checking = True
        self._set_environment_status("running", "正在确认运行环境……")
        self._log_preflight("运行环境复检开始")
        self._refresh_actions()
        backend = self.controller.selected_backend
        connection = self.controller.recheck_connection() if backend == "emulator" else None
        # 复检与实跑必须看同一套图（见 preflight.template_root_for_backend）：
        # 普通 Path 会让只有 PC 素材的成就领取被误判成缺图。
        template_root = template_root_for_backend(self.template_root, backend)

        def job() -> None:
            report = None
            error = None
            try:
                report = recorded_preflight(
                    self.data_root, backend, "start_recheck",
                    lambda: run_preflight(
                        window_backend=backend, adb_connection=connection,
                        pc_input_mode=self.controller.pc_input_mode,
                        pc_window_factory=self._pc_window_for_check,
                        pc_manual_check=False,
                    ),
                )
                if report.can_start:
                    # 只验真正要跑的路线；被后端筛掉的不许挡住其余勾选。
                    validate_start_plan(self.controller, template_root)
            except Exception as caught:  # noqa: BLE001
                error = caught
            self._bridge.start_done.emit(report, error)

        threading.Thread(target=job, name="epic7-qt-start-check", daemon=True).start()

    def _on_start_done(self, report: object, error: object) -> None:
        try:
            if self._closing or self._close_after_report or self._close_after_check:
                return
            if error is not None:
                if report is not None and report.can_start:
                    self._show_preflight_result(report, recheck=True)
                    self._clear_run_report_for_preflight()
                    self._log_preflight(f"任务检查失败：{error}")
                    self._set_log_expanded(True)
                    self._notify("error", "任务检查失败", str(error))
                else:
                    blocked = PreflightReport(PreflightStatus.BLOCK, str(error), error_code="ENV-UNKNOWN")
                    self._show_preflight_result(blocked, recheck=True)
                return
            self._show_preflight_result(report, recheck=True)
            if not report.can_start:
                return
            runnable, _skipped = self.controller.resolve_plan()
            if self.autoclicker.running:
                self._notify("warning", "连点器正在运行", "先停止连点器，再开始任务。")
                return
            if self._stop_timer is not None:
                self._stop_timer.stop()
            self._stop_requested_by_user = False
            self.controller.start()
            modes = "、".join(route_by_name(mode).display_label for mode, _ in runnable)
            self._append_log(f"已启动：{modes}")
            self._enter_floating_mode(
                tuple((mode, route_by_name(mode).label) for mode, _ in runnable)
            )
        except Exception as caught:
            self._notify("error", "无法启动", str(caught))
        finally:
            self._checking = False
            if self._close_after_check:
                self.close()
            elif not self._closing:
                self._refresh_actions()

    def _enter_floating_mode(self, routes: tuple[tuple[str, str], ...]) -> None:
        self._float_return_page = self.log_page
        self.switchTo(self.log_page)
        self._stopped_route = ""
        self.floating.start_run(routes)
        self.hide()
        self.floating.show_strip()

    def _return_to_main_window(self) -> None:
        self.floating.hide_all()
        if self._float_return_page is not None:
            self.switchTo(self._float_return_page)
        self._float_return_page = None
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _enter_floating_mode_again(self) -> None:
        if not self.floating.progress.total_count:
            return
        self._float_return_page = self.stackedWidget.currentWidget()
        self.hide()
        self.floating.show_strip()

    def _minimize_floating_to_taskbar(self) -> None:
        """Hide the companion without stopping the run; retain its return page."""
        self._minimize_from_float = True
        try:
            self.floating.hide_all()
            if self._float_return_page is not None:
                self.switchTo(self._float_return_page)
            self._float_return_page = None
            self.showMinimized()
        finally:
            self._minimize_from_float = False

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if (
            event.type() == QEvent.WindowStateChange
            and self.isMinimized()
            and not getattr(self, "_minimize_from_float", False)
            and getattr(self, "worker", None) is not None
            and self.worker.running
            and hasattr(self, "floating")
        ):
            # Defer to the event loop so native minimization can settle before hiding.
            QTimer.singleShot(0, self._after_manual_minimize)

    def _after_manual_minimize(self) -> None:
        if self.isMinimized() and self.worker.running and self.isVisible():
            self._enter_floating_mode_again()

    def _save_strip_position(self, pos: object) -> None:
        """沿用已有会话的位置字段，使升级后仍能找到窗口。"""
        if not (isinstance(pos, tuple) and len(pos) == 2):
            return
        try:
            x, y = int(pos[0]), int(pos[1])
        except (TypeError, ValueError):
            return
        previous = session.load(self._session_path) or session.SessionState()
        session.save(self._session_path, replace(previous, ball_pos={"x": x, "y": y}))

    def _on_stop_clicked(self) -> None:
        if not self.worker.running or self.floating.outcome == "stopping":
            return
        if not self._stop_requested_by_user:
            self._stop_requested_by_user = True
            self._stopped_route = self.floating.progress.active_mode
            self._start_stop_watchdog()
        try:
            self.controller.stop()
        except OSError:
            self._append_log("停止信号写入失败，可再次点击停止。超时后将尝试强制结束任务。")
            return
        self.floating.stop_requested()
        self._append_log("已发出安全停止请求。")

    def _start_stop_watchdog(self) -> None:
        """用主线程 QTimer 检查停止宽限；卡在底层调用时到期强制结束。"""
        self._stop_deadline = time.monotonic() + STOP_GRACE_MS / 1000
        if self._stop_timer is None:
            self._stop_timer = QTimer(self)
            self._stop_timer.timeout.connect(self._watch_stop)
        self._stop_timer.start(STOP_POLL_MS)

    def _watch_stop(self) -> None:
        if self._stop_timer is not None and not self.worker.running:
            self._stop_timer.stop()
            return
        if time.monotonic() < self._stop_deadline:
            return
        if self._stop_timer is not None:
            self._stop_timer.stop()
        seconds = STOP_GRACE_MS / 1000
        if self.worker.force_stop():
            self._append_log(
                f"等待 {seconds:.0f} 秒仍无响应，已强制结束本次运行。"
                "本次未执行收尾回大厅流程，游戏可能停留在中途；"
                "重新执行前需确认模拟器运行状态。"
            )
            self.floating.finish(130)
        else:
            self._append_log(
                f"等待 {seconds:.0f} 秒仍无响应且无法结束本次运行；"
                "需在任务管理器中手动结束助手进程。"
            )
        # 强行结束时读输出的线程可能还卡在那条阻塞的管道上（``事件=结束`` 不会来），
        # 所以这里必须自己把按钮状态收回来，不能等 finished 事件。
        self._refresh_actions()

    def _available_run_report(self) -> Path | None:
        """Resolve only the current run or explicitly restored run archive."""
        latest = self.worker.latest_report
        if latest is None and self._restored_report_name is not None:
            latest = self.data_root / "reports" / self._restored_report_name
        if latest is not None and latest.is_file():
            return latest
        return None

    def _refresh_diagnostic_button(self) -> None:
        path = self._available_run_report()
        button = self.export_button
        button.setText("查看诊断包" if path else "导出环境诊断")
        button.setToolTip(str(path) if path else "仅导出当前环境信息，不包含运行现场")
        button.setEnabled(not (self.worker.running or self.worker.finalizing))
        if path is not None and self._verdict_style(self._last_result_exit_code)[0] == OUTCOME_LABELS["failure"]:
            style = """QPushButton:enabled {
                background: #e2b75f; color: #152640;
                border: 1px solid #ffdfa0; border-radius: 6px;
                padding: 7px 12px;
            } QPushButton:hover:enabled { background-color: #efc674; }"""
        else:
            style = ""
        if button.styleSheet() != style:
            button.setStyleSheet(style)

    def _show_report_card(self, path: str) -> None:
        """Record the worker's generated diagnostic archive."""
        self._append_log(f"诊断包已生成：{path}")
        self._refresh_diagnostic_button()

    def _hide_report_card(self) -> None:
        self._refresh_diagnostic_button()

    @staticmethod
    def _select_report_file(path: Path) -> bool:
        """Select the exact archive rather than opening an ambiguous folder."""
        if sys.platform == "win32":
            try:
                subprocess.Popen(["explorer.exe", f"/select,{path}"])
            except OSError:
                return False
            return True
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _clear_run_report_for_preflight(self) -> None:
        """Keep the newer environment failure as the export target after restart."""
        self.worker.latest_report = None
        self._restored_report_name = None
        self._hide_report_card()
        previous = session.load(self._session_path)
        if previous is not None and previous.last_run is not None and previous.last_run.report_name:
            session.save(
                self._session_path,
                replace(previous, last_run=replace(previous.last_run, report_name=None)),
            )

    def _on_export_clicked(self) -> None:
        if self.worker.running:
            self._notify("warning", "本次运行尚未结束", "结束后可导出本次运行的诊断包。")
            return
        if self.worker.finalizing:
            self._notify("warning", "本次运行正在收尾", "收尾结束后再导出诊断包。")
            return
        # Run evidence is tied to that run, never to the current task selection.
        latest = self._available_run_report()
        self._refresh_diagnostic_button()
        if latest is not None:
            selected = self._select_report_file(latest)
            self._append_log(f"运行诊断包：{latest}")
            self._notify("success" if selected else "warning", "运行诊断包", str(latest))
            return
        try:
            path = export_diagnostics(
                None,
                root=self.data_root,
                output_dir=self.data_root / "reports",
            )
        except Exception as error:
            self._notify("error", "导出失败", str(error))
            return
        self._append_log(f"没有可用的运行诊断包，仅导出环境诊断：{path}")
        selected = self._select_report_file(path)
        self._notify(
            "success" if selected else "warning",
            "仅导出环境诊断（不含运行现场）" if selected else "环境诊断已导出，文件定位失败",
            str(path),
        )

    # ── 说明区 / 日志 / 会话 ────────────────────────────────────────────────

    def _show_usage_detail(self) -> None:
        """任务中心的默认说明；切换任务或分组后可从「使用说明」返回。"""
        self._detail_mode = None
        self._detail_group = None
        self._detail_usage = True
        self.detail_title.setText(USAGE_TITLE)
        lines = [USAGE_INTRO]
        lines.extend(f"· {item}" for item in USAGE_ITEMS)
        lines.append(NOTE_HEADING)
        lines.extend(f"· {text}" for text, _bold in NOTICE_ITEMS)
        emphasis = tuple(text for text, bold in NOTICE_ITEMS if bold)
        self.detail_body.setText(_detail_html("\n".join(lines), emphasis))
        self.pc_note.setText("")
        self.pc_note.setVisible(False)

    def _show_group_detail(self, group: str) -> None:
        self._detail_mode = None
        self._detail_group = group
        self._detail_usage = False
        self.detail_title.setText(f"{group} · 分组说明")
        self.detail_body.setText(
            _detail_html(
                group_description(group, self.controller.selected_backend),
                GROUP_EMPHASIS.get(group, ()),
            )
        )
        self._update_pc_note()

    def _show_route_detail(self, mode: str) -> None:
        route = route_by_name(mode)
        # 记下当前在看哪一条：切换窗口后端时要重算标题下面那行「能不能跑」，
        # 否则会把上一个后端的结论留在屏幕上（切换后不点别的路线就会看到假提示）。
        self._detail_mode = mode
        self._detail_usage = False
        self.detail_title.setText(route.display_label)
        self.detail_body.setText(
            _detail_html(route.description, ROUTE_EMPHASIS.get(mode, ()))
        )
        self._update_pc_note(mode)

    def _update_pc_note(self, mode: str | None = None) -> None:
        """根据 catalog.unavailable_note 展示当前后端的路线支持说明。"""
        note = self.controller.route_note(mode) if mode is not None else ""
        self.pc_note.setText(note)
        self.pc_note.setVisible(bool(note))

    def _log_preflight(self, line: str) -> None:
        self._append_log(line)
        try:
            append_preflight_log(self.data_root, self.controller.selected_backend, line)
        except OSError as error:
            self._append_log(f"环境检测日志写入失败：{error}")

    def _append_log(self, line: str) -> None:
        # 行数上限由 QTextDocument.setMaximumBlockCount(2000) 兜住，这里只管追加。
        self.log_text.appendPlainText(line)
        if self.floating.outcome in {"running", "stopping"}:
            self.floating.append_log(line)

    def _poll_worker(self) -> None:
        for event in self.worker.drain_events():
            if event.kind == "log":
                self._append_log(event.message)
                self.floating.note_line(event.message)
            elif event.kind == "started":
                self._restored_report_name = None
                self._last_result_exit_code = None
                # 新一轮开跑：先把上一次的结果收起来，免得两轮结论叠在一起。
                self.result_title.setText("本次运行进度")
                self.result_text.clear()
                self.result_scroll.hide()
                self._detail_rows = ()
                self._detail_by_label = {}
                self.run_meta.clear()
                self.run_meta.hide()
                self.run_reason.clear()
                self.run_reason.hide()
                self._hide_report_card()
                self._set_log_expanded(True)
                self._append_log("自动化已启动。")
            elif event.kind == "report":
                self._show_report_card(event.message)
            elif event.kind == "stopping":
                self._append_log("正在安全停止……")
                self.floating.stop_requested()
            elif event.kind == "finished":
                if self._stop_timer is not None:
                    self._stop_timer.stop()
                self._append_log(f"运行结束（退出码 {event.exit_code}）。")
                exit_code = 130 if self._stop_requested_by_user else event.exit_code
                if exit_code == 130 and not self._stopped_route:
                    self._stopped_route = self.floating.progress.active_mode
                self.floating.note_line(event.message or f"运行结束（退出码 {event.exit_code}）。")
                self.floating.finish(exit_code)
                self._save_last_run(
                    event.exit_code, output=event.finished_output, report=event.finished_report,
                )
                # 收尾巡检刚写完新的读数：提醒条立刻换成本轮结果。
                self._refresh_reminder()
                self._maybe_schedule_shutdown(event.exit_code)
        running = self.worker.running
        if running != self._last_running:
            self._last_running = running
            self._refresh_actions()
        self._refresh_diagnostic_button()
        if self._close_after_report and not running and not self.worker.finalizing:
            self._close_after_report = False
            self.close()

    def _save_session(self) -> None:
        previous = session.load(self._session_path) or session.SessionState()
        session.save(
            self._session_path,
            replace(
                previous,
                selection=tuple(self.controller.selection),
                cycles=dict(self.controller.cycles),
                backend=self.controller.selected_backend,
                pc_input_mode=self.controller.pc_input_mode,
                params={
                    mode: dict(values)
                    for mode, values in self.controller.options.items()
                },
                countdown_reminder=self.controller.countdown_reminder,
            ),
        )

    def _save_last_run(
        self, exit_code: int | None, *, output: tuple[str, ...] | None = None,
        report: Path | None = None,
    ) -> None:
        from datetime import datetime

        previous = session.load(self._session_path) or session.SessionState()
        if output is None:
            output, report = self.worker.recent_output, self.worker.latest_report
        summary, detail_lines = extract_run_result(output)
        report_name = (
            session.run_report_name(report.name)
            if report is not None and report.parent == self.data_root / "reports"
            else None
        )
        if summary is None:
            if report_name is None:
                if previous.last_run is not None and previous.last_run.report_name is not None:
                    session.save(
                        self._session_path,
                        replace(previous, last_run=replace(previous.last_run, report_name=None)),
                    )
                return
            summary = "本次运行未输出结果摘要"
        details = "\n".join(detail_lines)
        at = datetime.now().strftime("%Y-%m-%d %H:%M")
        session.save(
            self._session_path,
            replace(
                previous,
                last_run=session.LastRun(
                    at=at,
                    summary=summary,
                    exit_code=exit_code,
                    details=details,
                    report_name=report_name,
                ),
            ),
        )
        self._show_run_result(at, summary, details, exit_code)

    def _show_run_result(
        self,
        at: str,
        summary: str,
        details: str,
        exit_code: int | None = None,
    ) -> None:
        """有逐条明细就排成行；拆不出来（旧存档、旧格式）就回落成整段文本。

        ``exit_code`` 只在首屏还原时用得上：那次没有 ``floating`` 状态可读，
        结论词只能从存档里的退出码推。
        """
        text = details.strip() or summary.strip()
        if not text:
            return
        text = text.replace("企鹅批量购买", route_by_name("penguin_purchase").label)
        self.result_title.setText(f"本次运行结果 · {at}" if at else "本次运行结果")
        rows, headline, extra = parse_result_details(text.splitlines())
        self._detail_rows = rows
        self._detail_by_label = {row.label: row for row in rows}
        if rows:
            self.result_scroll.hide()
        else:
            # 一行都拆不出来：整段照旧显示，一个字都不丢。
            self.result_text.setText(text)
            self.result_scroll.show()
        # 详情晚于行到达，必须让行重建一次才能带上轮次、用时与原因。
        self._shown_rows = ()
        self._render_run()
        self._show_verdict(at, headline, extra, exit_code)
        self._refresh_diagnostic_button()

    def _show_verdict(
        self,
        at: str,
        headline: str,
        extra: tuple[str, ...],
        exit_code: int | None,
    ) -> None:
        """结论带只写两件事：这轮成没成、第一处卡在哪。"""
        self._last_result_exit_code = exit_code
        text, color = self._verdict_style(exit_code)
        self.run_title.setText(text)
        set_label_color(self.run_title, color)
        elapsed = elapsed_of(headline)
        parts = [f"总用时 {elapsed}"] if elapsed else []
        self.run_meta.setText(" · ".join(parts))
        self.run_meta.setVisible(bool(parts))
        culprit = next(
            (row for row in self._shown_rows if row.tone == "danger" and row.reason), None
        )
        if culprit is None:
            culprit = next((row for row in self._shown_rows if row.reason), None)
        reason = f"{culprit.label}：{culprit.reason}" if culprit is not None else ""
        if not reason:
            aborted = next((line for line in extra if line.startswith("已中止")), "")
            reason = aborted.partition("：")[2]
        self.run_reason.setText(reason)
        self.run_reason.setVisible(bool(reason))

    def _verdict_style(self, exit_code: int | None) -> tuple[str, str]:
        outcome = self.floating.outcome
        if (
            (outcome == "success" or (outcome not in _VERDICT_COLORS and exit_code == 0))
            and any(row.status == "未完成" for row in self._detail_rows)
        ):
            outcome = "resource_exhausted"
        if (
            (
                outcome in {"success", "resource_exhausted"}
                or (outcome not in _VERDICT_COLORS and exit_code in {0, 2})
            )
            and any(row.status == "正常结束" for row in self._detail_rows)
            and all(row.status in {"完成", "正常结束"} and not row.note for row in self._detail_rows)
        ):
            return "正常结束", _VERDICT_COLORS["success"]
        if outcome in _VERDICT_COLORS:
            return OUTCOME_LABELS[outcome], _VERDICT_COLORS[outcome]
        if exit_code != 130 and any(row.status == "待确认" for row in self._detail_rows):
            return OUTCOME_LABELS["awaiting_confirmation"], _VERDICT_COLORS["awaiting_confirmation"]
        if exit_code == 2 and self._detail_rows and all(
            row.status == "完成" and not row.note for row in self._detail_rows
        ):
            return OUTCOME_LABELS["success"], _VERDICT_COLORS["success"]
        key = {0: "success", 2: "resource_exhausted", 130: "stopped"}.get(exit_code, "failure")
        return OUTCOME_LABELS[key], _VERDICT_COLORS[key]

    def _set_log_expanded(self, expanded: bool) -> None:
        """同步日志文本可见性、高度上限及布局伸缩，收起时释放空间。"""
        self._log_expanded = expanded
        self.log_text.setVisible(expanded)
        self.log_text.setMaximumHeight(16777215 if expanded else 0)
        self.log_caption.setText("· 最近记录 / 可滚动" if expanded else "· 已收起")
        self.log_toggle_button.setText("收起" if expanded else "展开")
        self.log_clear_button.setVisible(expanded)
        self.log_content_layout.setStretchFactor(self.log_text, 1 if expanded else 0)
        self.logs_content_layout.setStretchFactor(self.live_log_card, 1 if expanded else 0)
        self._apply_log_height()

    def _apply_log_height(self) -> None:
        """展开时固定为可用页面高度的约三分之一；手动收起时释放空间。"""
        if self._log_expanded:
            height = max(132, round(self.stackedWidget.height() / 3))
            self.live_log_card.setFixedHeight(height)
        else:
            self.live_log_card.setMinimumHeight(0)
            self.live_log_card.setMaximumHeight(16777215)

    # ── 跑完自动关机 ────────────────────────────────────────────────────────

    def _on_shutdown_toggled(self, checked: bool) -> None:
        if self._suspend_events:
            return
        if checked:
            self._append_log(
                f"已启用「跑完自动关机」：本次任务结束后 {SHUTDOWN_DELAY_SECONDS} 秒"
                "执行关机，期间可通过「取消关机」撤销。"
            )
            return
        self._append_log("已关闭「跑完自动关机」。")
        # 跑完之后回来把开关关掉：顺手撤销已经排定的关机，别让它偷偷关。
        self._cancel_shutdown()

    def _maybe_schedule_shutdown(self, exit_code: int | None) -> None:
        """按本轮显式开关决定自动关机；手动停止不触发。"""
        if not self.shutdown_switch.isChecked():
            return
        if exit_code == 130 or self._stop_requested_by_user:
            self._append_log("本次为手动停止，不执行自动关机。")
            return
        # 请求模拟器退出后再按既定关机策略处理。
        action = self.emulator_quit.begin()
        if action == "waiting":
            self._append_log("关机前等待模拟器自行退出，退出后进入关机倒计时。")
            self._show_shutdown_status("等待模拟器退出后关机")
            self._start_shutdown_wait_timer()
            return
        if action == "quit_failed":
            self._append_log(
                "未能请求模拟器退出（未找到模拟器或退出指令执行失败），按原流程关机。"
            )
        self._schedule_shutdown_now()

    def _schedule_shutdown_now(self) -> None:
        """模拟器已退（或本来就没开）：排定关机并开始倒计时。"""
        if not self.shutdown.schedule():
            self._show_shutdown_status("")
            self._append_log("自动关机未排定（关机命令执行失败），设备保持开机。")
            return
        self._show_shutdown_status("已排定自动关机")
        self._start_shutdown_timer()
        self._append_log(
            f"每日任务已结束，{SHUTDOWN_DELAY_SECONDS} 秒后执行自动关机；"
            "期间可通过「取消关机」撤销。"
        )
        self._notify(
            "warning",
            "任务已结束",
            f"{SHUTDOWN_DELAY_SECONDS} 秒后执行自动关机。"
            "如需取消，可使用「取消关机」。",
        )

    def _start_shutdown_wait_timer(self) -> None:
        if self._shutdown_wait_timer is None:
            self._shutdown_wait_timer = QTimer(self)
            self._shutdown_wait_timer.setInterval(1000)
            self._shutdown_wait_timer.timeout.connect(self._on_shutdown_wait_tick)
        self._shutdown_wait_timer.start()

    def _on_shutdown_wait_tick(self) -> None:
        state = self.emulator_quit.poll()
        if state == "waiting":
            return
        assert self._shutdown_wait_timer is not None
        self._shutdown_wait_timer.stop()
        if state == "timeout":
            self._append_log(
                f"模拟器 {int(self.emulator_quit.timeout_seconds)} 秒内未退出，"
                "仍按原流程关机 —— 本次可能不干净；"
                "下次开机若进入修复界面，按 Enter 选择继续启动即可。"
            )
        else:
            self._append_log("模拟器已退出。")
        self._schedule_shutdown_now()

    def _start_shutdown_timer(self) -> None:
        if self._shutdown_timer is None:
            self._shutdown_timer = QTimer(self)
            self._shutdown_timer.setSingleShot(True)
            self._shutdown_timer.timeout.connect(self._on_shutdown_deadline)
        self._shutdown_timer.start(SHUTDOWN_DELAY_SECONDS * 1000)

    def _on_shutdown_deadline(self) -> None:
        """到点了：电脑马上要关，按钮留着只会让人误会还来得及。"""
        self.shutdown.scheduled = False
        self._show_shutdown_status("")

    def _show_shutdown_status(self, message: str) -> None:
        self.cancel_shutdown_button.setVisible(bool(message))
        self.log_cancel_shutdown_button.setVisible(bool(message))
        self.floating.set_status_notice(message)

    def _on_cancel_shutdown_clicked(self) -> None:
        if self._cancel_shutdown():
            self._notify("success", "自动关机已取消", "设备保持开机。")
        else:
            self._notify("error", "取消自动关机失败", "需手动撤销已排定的关机。")

    def _cancel_shutdown(self) -> bool:
        """撤销排定的关机；返回「现在确实没有待执行的关机」。

        没排定过就什么都不做（不执行 ``shutdown /a``），返回 ``True``。
        """
        # 还在等模拟器退出时也要能叫停：停掉轮询就不会再排定关机。
        # 但已经发出去的 quitall 收不回来 —— 模拟器仍会关，日志要说清楚。
        if self._shutdown_wait_timer is not None:
            if self._shutdown_wait_timer.isActive():
                self._append_log("已停止等待关机；已经发出的模拟器关闭请求收不回来。")
            self._shutdown_wait_timer.stop()
        if self.shutdown.scheduled:
            if not self.shutdown.cancel():
                self._append_log("取消自动关机未成功；需手动执行 shutdown /a。")
                return False
            self._append_log("已取消自动关机，设备保持开机。")
        if self._shutdown_timer is not None:
            self._shutdown_timer.stop()
        self._show_shutdown_status("")
        return True

    def _initial_size(self) -> tuple[int, int]:
        """尽量使用设计稿尺寸，同时适应当前工作区。"""
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if available is None or available.isEmpty():
            return 1180, 800
        width = min(max(int(available.width() * 0.76), 880), 1440)
        height = min(max(int(available.height() * 0.86), 600), 900)
        return min(width, available.width()), min(height, available.height())

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        # The page scrolls vertically. Windows must not use the wrapped content's
        # preferred height as the top-level window's minimum tracking height.
        return False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not getattr(self, "_route_grids", None):
            return
        if hasattr(self, "run_routes"):
            QTimer.singleShot(0, self._fit_run_rows)
        compact = self.width() <= 1000
        columns = 2 if compact else 3
        if columns != self._route_columns:
            self._route_columns = columns
            self._set_route_view(self._list_view)
        nav_width = 140 if compact else 164
        navigation = self.navigationInterface
        navigation.setExpandWidth(nav_width)
        navigation.panel.setFixedWidth(nav_width)
        navigation.setFixedWidth(nav_width)
        for name in ("taskView", "logView", "toolsView", "aboutView"):
            item = navigation.widget(name)
            item.setFixedSize(nav_width - 22, 43)
            item.itemWidget.setFixedSize(nav_width - 22, 43)
        short = self.height() <= 720
        margin = 11 if compact else 17
        if hasattr(self, "detail_art"):
            for layout in (self.task_content_layout, self.logs_content_layout, self.about_content_layout):
                layout.setContentsMargins(margin, 8, margin, 12)
            self.detail_art.setFixedSize(42 if short else 58, 42 if short else 58)
            self.sidebar_mascot.setFixedHeight(102 if short else 112)
            self.sidebar_landscape.setFixedHeight(70 if short else 94)
            self._apply_log_height()

    def _restore_geometry(self, previous: session.SessionState | None) -> None:
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        saved = previous.window if previous is not None else None
        geometry = None
        if saved is not None:
            try:
                x, y, w, h = (int(saved[key]) for key in ("x", "y", "w", "h"))
                if w > 200 and h > 150 and (
                    available is None
                    or (w <= available.width() * 0.85 and h <= available.height() * 0.85)
                ):
                    geometry = (x, y, w, h)
            except (KeyError, TypeError, ValueError):
                pass
        if geometry is not None:
            x, y, w, h = geometry
            self.resize(max(w, self.minimumWidth()), max(h, self.minimumHeight()))
            # Session coordinates are client geometry; QWidget.move positions the outer frame.
            offset = self.geometry().topLeft() - self.frameGeometry().topLeft()
            self.move(x - offset.x(), y - offset.y())
        elif available is not None and not available.isEmpty():
            frame = self.frameGeometry()
            self.move(available.left() + (available.width() - frame.width()) // 2,
                      available.top() + (available.height() - frame.height()) // 2)
        self._clamp_window_frame()

    def _clamp_window_frame(self) -> None:
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if available is None or available.isEmpty():
            return
        frame = self.frameGeometry()
        # Include native decorations and the actual minimum client size.
        extra_width = max(0, frame.width() - self.width())
        extra_height = max(0, frame.height() - self.height())
        self.resize(max(self.minimumWidth(), min(self.width(), available.width() - extra_width)),
                    max(self.minimumHeight(), min(self.height(), available.height() - extra_height)))
        frame = self.frameGeometry()
        self.move(max(available.left(), min(frame.left(), available.right() - frame.width() + 1)),
                  max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1)))

    def _notify(self, kind: str, title: str, content: str) -> None:
        """InfoBar 的版本间签名有差异；挂了就退回日志，绝不让提示把界面弄崩。"""
        try:
            getattr(InfoBar, kind)(
                title=title,
                content=content,
                parent=self,
                duration=4000,
                position=InfoBarPosition.TOP,
            )
        except Exception:
            self._append_log(f"[{kind}] {title}：{content}")

    def _confirm_stop_and_exit(self) -> bool:
        dialog = MessageBox(
            "退出助手", "任务正在运行，是否停止任务并退出助手？", self,
        )
        dialog.yesButton.setText("停止并退出")
        dialog.cancelButton.setText("取消")
        dialog.yesButton.setAutoDefault(False)
        dialog.cancelButton.setDefault(True)
        dialog.cancelButton.setFocus()
        return bool(dialog.exec())

    def closeEvent(self, event) -> None:  # noqa: N802 —— Qt 的回调名
        if self.worker.running:
            event.ignore()
            if self._close_after_report or not self._confirm_stop_and_exit():
                return
            # 复用安全停止与既有诊断收尾入口；收尾完成前不退出。
            self._close_after_report = True
            if self.worker.running:
                self._on_stop_clicked()
            self._refresh_actions()
            return
        # 确实退出时取消后续连点；取消退出不改变运行状态。
        self.autoclicker.stop()
        if self._autoclicker_dialog is not None:
            self._autoclicker_dialog.close()
        if self.worker.finalizing:
            event.ignore()
            if not self._close_after_report:
                self._close_after_report = True
                self._refresh_actions()
                self._notify("info", "本次运行正在收尾", "收尾结束后会自动关闭窗口。")
            return
        if self._checking:
            event.ignore()
            self._close_after_check = True
            self._notify("info", "环境检测正在收尾", "检测结束后将恢复游戏窗口并退出。")
            return
        self._close_after_check = False
        self._close_after_report = False
        # The reader can finish between timer ticks; persist its queued result before quitting.
        self._poll_worker()
        self.floating.hide_all()
        self.run_animation.stop()
        self._closing = True
        ownership = current_session()
        if ownership is not None and ownership.owns_window:
            try:
                Epic7PcWindow().restore_desktop_window()
            except Exception as error:
                self._append_log(f"游戏窗口恢复未完成：{error}")
                QMessageBox.warning(self, "游戏窗口未恢复", f"{error}\n恢复记录已保留。")
        self._save_session()
        geometry = self.geometry()
        previous = session.load(self._session_path) or session.SessionState()
        session.save(
            self._session_path,
            replace(
                previous,
                window={
                    "x": geometry.x(),
                    "y": geometry.y(),
                    "w": geometry.width(),
                    "h": geometry.height(),
                },
            ),
        )
        super().closeEvent(event)


def _apply_cjk_font(app: QApplication) -> None:
    """显式挑一个**这台机器上真有**的中文字体。

    qfluentwidgets 的默认字体族写着「Microsoft YaHei UI」，在精简环境、部分
    Linux/容器以及 Qt 的 offscreen 平台里并不存在 —— 那时中文全渲染成方块，
    而界面代码一点错都没有。宁可退到 Noto / 宋体，也不要方块。
    """
    families = set(QFontDatabase.families())
    for name in (
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "PingFang SC",
        "Noto Sans CJK SC",
        "Noto Sans SC",
        "SimHei",
        "SimSun",
    ):
        if name in families:
            font = QFont(name)
            font.setPixelSize(13)
            app.setFont(font)
            return


def configure_qt() -> None:
    """必须在 QApplication 实例化**之前**调用（参考项目同位置）。"""
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )


def apply_theme(app: QApplication) -> None:
    """Fluent 控件和原生窗口使用相同的深色背景。"""
    app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    app.setApplicationDisplayName(brand.APP_NAME)
    app.setWindowIcon(brand.app_icon())
    _apply_cjk_font(app)
    setTheme(Theme.DARK)
    apply_c1_palette(app)
    try:
        setThemeColor(brand.BLUE)
    except Exception:
        pass


def main() -> int:
    configure_qt()
    app = QApplication(sys.argv)
    apply_theme(app)
    worker = WorkerController(repo_parent=REPO_PARENT, data_root=DATA_ROOT)
    controller = DesktopController(worker=worker)
    window = QtDesktopWindow(
        controller=controller,
        worker=worker,
        data_root=DATA_ROOT,
        template_root=TEMPLATE_ROOT,
    )
    if not window.consented and os.environ.get("ARKY_UPDATE_READY"):
        # 新版界面已初始化，安装确认不依赖用户阅读须知的时间或选择。
        acknowledge_startup()
    if not window._ensure_consent():
        window._poll_timer.stop()
        return 0

    window._acquire_pc_session()
    window._sync_from_controller()
    window.show()
    telemetry_poc.app_started(DATA_ROOT, PRODUCT_VERSION)
    QTimer.singleShot(400, window, window._start_update_check)
    if os.environ.get("ARKY_UPDATE_READY"):
        window.setEnabled(False)

        def confirm_update_start() -> None:
            acknowledge_startup()
            window.setEnabled(True)

        QTimer.singleShot(500, confirm_update_start)
    try:
        return app.exec()
    finally:
        telemetry_poc.close()
        # Abnormal process termination leaves the verified recovery record for the next start.
        window._release_pc_session()
