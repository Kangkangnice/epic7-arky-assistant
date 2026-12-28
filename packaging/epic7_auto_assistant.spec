# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 目录版（onedir）打包配置。

用法（由 ``packaging/build.py`` 调用）::

    python -m PyInstaller --noconfirm --clean packaging/epic7_auto_assistant.spec

为什么是 onedir 而不是 onefile：onefile 每次启动都要把几十兆解压到临时目录，
首次启动慢、杀毒软件更容易拦，模板路径也多一层临时目录的不确定性。
体积代价换来的是「双击就能开」，这一档不值得省。

⚠️ 模板必须落在 ``auto_game_unified/games/epic7/templates``：
``desktop_qt/app.py`` 的 ``TEMPLATE_ROOT`` 由 ``__file__`` 往上两级算出来，
打包后 ``__file__`` 在 ``_internal/auto_game_unified/desktop_qt/app.py``，
往上两级正好是 ``_internal/auto_game_unified``。改这里的 dest 之前先算一遍。
"""

from pathlib import Path
from importlib.metadata import distribution

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

REPO = Path(SPECPATH).resolve().parent
WORKSPACE = REPO.parent

# Reject forbidden resources before PyInstaller collects the whole template tree.
import sys
sys.path.insert(0, str(WORKSPACE))
from auto_game_unified.games.epic7.template_paths import validate_production_resources
validate_production_resources(REPO / "games" / "epic7" / "templates")

# ⚠️ Qt / Fluent 界面（2026-11-09 起是**唯一**界面）自带一套字体图标与样式资源，
# PyInstaller 不会自动收进包 —— 少了它们的表现是「窗口能开，但所有图标都是空白」。
_QFLUENT_DATAS = collect_data_files("qfluentwidgets")
_QFLUENT_MODULES = collect_submodules("qfluentwidgets")

# ⚠️ OCR 引擎（RapidOCR）的 config.yaml + 三个 onnx 模型 + 字表不是 .py，
# PyInstaller 官方 hooks（hooks-contrib 2026.10）里**没有** rapidocr_onnxruntime，
# 只靠 import 分析只会收模块、不收数据。漏收的表现不是「OCR 识别不准」，而是
# **所有 OCR 路线一进入就崩**：``FileExistsError: ...config.yaml does not exist!``
# （0.1.1 实机复现，2026-12-01）。这条由 ``entry.py`` 自检里的 OCR 引擎项守着。
_RAPIDOCR_DATAS = collect_data_files("rapidocr_onnxruntime")

# ⚠️ 这三个子包名在 ``config.yaml`` 里是**顶层**名字（``module_name: ch_ppocr_v3_det``），
# rapidocr 用 ``sys.path.append(<rapidocr 目录>)`` + ``importlib.import_module`` 动态加载，
# PyInstaller 的静态分析看不见这条路径。只收数据不收模块的话，冻结后 ``_internal`` 里
# 会有同名目录（被当成空的命名空间包），``getattr(..., 'TextDetector')`` 直接
# ``AttributeError``（2026-12-01 打包实测）。必须按顶层名显式收集。
# ⚠️ 它们不是 site-packages 顶层的包，必须把 rapidocr 目录加进 pathex 才解析得到 ——
# 否则 hiddenimports 会被**静默跳过**，报错还是同一个 AttributeError。
import rapidocr_onnxruntime

_RAPIDOCR_ROOT = Path(rapidocr_onnxruntime.__file__).resolve().parent
_RAPIDOCR_MODULES = ["ch_ppocr_v3_det", "ch_ppocr_v2_cls", "ch_ppocr_v3_rec"]

# MaaToolkit 及 ADB 枚举所需的原生依赖放在包内独立目录。
_MAA_BIN = Path(distribution("MaaFw").locate_file("maa/bin"))
_MAA_LIBRARIES = (
    "MaaToolkit", "MaaFramework", "MaaControlUnit", "MaaAdbControlUnit", "MaaUtils",
    "opencv_world4_maa", "fastdeploy_ppocr_maa", "onnxruntime_maa", "webgpu_dawn_maa",
)

a = Analysis(
    [str(REPO / "packaging" / "entry.py")],
    pathex=[str(WORKSPACE), str(_RAPIDOCR_ROOT)],
    binaries=[(str(_MAA_BIN / f"{name}.dll"), "maa/bin") for name in _MAA_LIBRARIES],
    datas=[
        (
            str(REPO / "games" / "epic7" / "templates"),
            "auto_game_unified/games/epic7/templates",
        ),
        # 亚卡助手品牌素材：主界面插画、结算插画、悬浮球贴纸与窗口图标。
        # 少收它们的表现是「窗口能开，插画与图标全空白」。
        (
            str(REPO / "desktop_qt" / "assets"),
            "auto_game_unified/desktop_qt/assets",
        ),
        (
            str(REPO / "desktop_qt" / "app.ico"),
            "auto_game_unified/desktop_qt",
        ),
    ]
    + _QFLUENT_DATAS
    + _RAPIDOCR_DATAS + copy_metadata("windows-capture"),
    hiddenimports=(
        list(_QFLUENT_MODULES)
        + _RAPIDOCR_MODULES
        + ["windows_capture", "win32gui", "win32api", "win32con", "pywintypes"]
    ),
    hookspath=[],
    runtime_hooks=[],
    # ⚠️ 整个包按**源码**收集，不压成 pyc。
    # 历史原因：以前 ``modes.py`` 的加载期自查用 ``inspect.getsource`` 读路线源码
    # （判断「结论门槛有没有被 super() 接回去」），压成 pyc 后打包版一启动就
    # ``OSError: could not get source code``（2026-10-19 实测）。
    # 2026-11-19 起该自查已改成**运行时标记**，不再读源码；这里保留按源码收集，
    # 代价只是多带约 1.5 MB 的 .py，本项目是 MIT 开源的，没有「藏源码」这个需求。
    # 也就是说：这一行**不再是**结论门槛的依赖，别再拿它当「门槛需要源码」的证据。
    module_collection_mode={"auto_game_unified": "py"},
    # 测试、夹具、开发缓存一律不进包：安装包只需要「跑起来必需」的东西。
    # 不排除 unittest 之类的标准库：省不了几兆，但一旦某个依赖在 import 期用到它，
    # 故障会藏在「只在打包版出现」的那一类里，排查成本远高于这点体积。
    #
    # ⚠️ 以前这里排除了 ``auto_game_unified.desktop_qt`` + ``PySide6`` +
    # ``qfluentwidgets``，理由是「默认界面只用 tkinter，Qt 是可选入口」。
    # 2026-11-09 删掉 Tk 界面之后这条理由不存在了 —— 再排除就是打出一个没有
    # 界面、双击即崩的包。**别再按旧体积预算把 Qt 加回排除列表。**
    excludes=[
        "auto_game_unified.tests",
        "pytest",
        "_pytest",
        # 其余 Qt 绑定不用，留着排除能少几十兆。
        "PyQt5",
        "PyQt6",
        "PySide2",
        "shiboken2",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

# ⚠️ 剔掉 OpenCV 的 videoio ffmpeg 后端（两个 DLL，原始共 51.9 MB）—— 2026-10-20 加。
#
# 事实依据：全仓库搜 `VideoCapture` / `VideoWriter` **零命中**，我们用 cv2 只做
# `imread` / `matchTemplate`。这两个 DLL 是 PyInstaller 按「整个 cv2 目录」收集
# 时顺带拖进来的。删掉之后实测跑过一次 ``--self-check``：**结果通过**，
# 305 张模板、15 条路线全部加载，退出码 0。
#
# 收益：免安装版 88.0 MB → 63.3 MB（压缩后省 24.7 MB）。
#
# ⚠️ 别顺手把整个 ``cv2/`` 都过滤掉 —— `cv2.pyd`（71.5 MB）是真正的 OpenCV 本体，
# 少了它程序起不来。这里只按文件名前缀剔 videoio 那两个。
# `build.py` 的打包冒烟里有一条断言守着「它们真的不在产物里」，别绕过它。
_VIDEOIO_FFMPEG_PREFIX = "opencv_videoio_ffmpeg"
_WINDOWS_ICU_DLLS = {"icu.dll", "icuin.dll", "icuuc.dll"}


def _exclude_binary(entry) -> bool:
    name = Path(entry[0]).name.casefold()
    # Qt 依赖 Windows 的 ICU 接口，构建环境中同名的旧库会导致 QtCore 无法导入。
    return _VIDEOIO_FFMPEG_PREFIX in name or name in _WINDOWS_ICU_DLLS


a.binaries = [entry for entry in a.binaries if not _exclude_binary(entry)]
a.datas = [entry for entry in a.datas if not _exclude_binary(entry)]

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ArkyAssistant",
    icon=str(REPO / "desktop_qt" / "app.ico"),
    debug=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ArkyAssistant",
)
