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

# Qt / Fluent 是正式桌面界面；收集字体图标及样式资源，避免冻结后图标缺失。
_QFLUENT_DATAS = collect_data_files("qfluentwidgets")
_QFLUENT_MODULES = collect_submodules("qfluentwidgets")

# RapidOCR 配置、模型、字表必须随包收集，import 分析不足以发现这些资源。
# entry.py 的冻结包 OCR 自检验证引擎能初始化。
_RAPIDOCR_DATAS = collect_data_files("rapidocr_onnxruntime")

# RapidOCR 按配置中的顶层模块名动态导入检测、分类、识别子包。
# 静态分析无法发现这条路径；需显式收集模块并将 RapidOCR 根加入 pathex。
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
    # 按源码收集开源业务包。结论门槛使用运行时标记，不依赖源码检查；
    # 其他源码检查与数据资源仍按冻结包自检验证，不随意改收集方式。
    module_collection_mode={"auto_game_unified": "py"},
    # 测试、夹具、开发缓存一律不进包：安装包只需要「跑起来必需」的东西。
    # 不排除 unittest 之类的标准库：省不了几兆，但一旦某个依赖在 import 期用到它，
    # 故障会藏在「只在打包版出现」的那一类里，排查成本远高于这点体积。
    #
    # 正式界面依赖 desktop_qt、PySide6 和 qfluentwidgets，不得排除。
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

# 图像识别不调用 OpenCV videoio；仅过滤其 ffmpeg 后端 DLL，不过滤 cv2 本体。
# build.py 的冻结包验收核对过滤结果，并验证生产模板与路线可加载。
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
