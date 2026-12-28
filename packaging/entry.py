"""打包入口：自检、工作进程、桌面界面三条路。

打包版是 ``console=False``（不给用户弹黑窗），所以自检结果不能只靠 ``print``：
它同时写进 ``<运行产物根>/runtime_logs/self_check.txt``，并用退出码表示成败。
``packaging/build.py`` 打完包就靠这两样东西做冒烟验证。

⚠️ 桌面端跑每日任务时，父进程会把**同一个 exe** 加上 ``--worker`` 再启动一次
（``desktop/worker.py``）：冻结后没有独立的 ``python.exe``，不加这个分支就会把
业务参数送进界面，弹出第二个窗口。``--worker`` 必须放在参数最前面。

用法::

    ArkyAssistant.exe --self-check
    ArkyAssistant.exe --worker --daily --daily-tasks arena:1 ...
    ArkyAssistant.exe
"""

from __future__ import annotations

import sys
from pathlib import Path

# 源码直接跑 ``python packaging/entry.py`` 时，工作区还没进 sys.path。
# parents[2] 为包目录的父目录，确保 auto_game_unified 可导入；冻结版不执行此分支。
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def probe_image_io(data_dir: Path, template_root: Path) -> str:
    """用**生产**的写图与读图通道跑一次往返，返回一句可读的结论。

    ⚠️ 为什么自检必须真的碰图片：用户目录常带中文（``%LOCALAPPDATA%`` 在中文
    用户名下就是 ``C:/Users/张三/AppData/Local``），而 Windows 版 OpenCV 的
    ``imread``/``imwrite`` 按 ANSI 窄字符路径打开文件，只返回 None/False、不抛错。
    文本报告可写不代表图片 I/O 可用，必须验证生产读写通道。

    写走 ``Runtime.save_current_frame``（诊断图的生产通道），读走
    ``matcher.load_template``（模板/帧的生产通道），并逐元素比对像素。
    """
    import shutil

    import numpy as np

    from auto_game_unified.core.matcher import load_template
    from auto_game_unified.core.runtime import Runtime

    frame = np.zeros((12, 9, 3), dtype=np.uint8)
    frame[:, :] = (17, 200, 3)
    frame[0, 0] = (1, 2, 3)
    probe_dir = data_dir / "runtime_logs" / ".self_check_probe"
    try:
        runtime = Runtime(lambda: frame, lambda point: None, diagnostic_dir=probe_dir)
        written = runtime.save_current_frame(frame)
        read_back = load_template(str(written))
        if read_back.shape != frame.shape or not np.array_equal(read_back, frame):
            raise ValueError(f"回读像素与写入不一致：{read_back.shape} vs {frame.shape}")
        # 额外读取一张路径含非 ASCII 字符的实际素材，验证安装资源的 Unicode 路径。
        chinese_named = None
        if template_root.is_dir():
            chinese_named = next(
                (path for path in template_root.rglob("*.png") if not str(path).isascii()),
                None,
            )
        if chinese_named is not None and load_template(str(chinese_named)).size == 0:
            raise ValueError(f"中文文件名模板读不出像素：{chinese_named.name}")
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
    return f"写图与模板读取可回读且像素一致（{written.name}）"


def _self_check() -> int:
    from auto_game_unified.core.data_paths import data_root, package_root
    from auto_game_unified.desktop.catalog import (
        PAUSED_ROUTES,
        PC_READY_ROUTES,
        PRODUCT_NAME,
        PRODUCT_VERSION,
        ROUTES,
    )
    from auto_game_unified.games.epic7.modes import OFFLINE_ROUTES
    from auto_game_unified.desktop.preflight import (
        template_root_for_backend,
        validate_route_templates,
    )
    from auto_game_unified.games.epic7.modes import PC_ONLY_ROUTES
    from auto_game_unified.games.epic7.template_paths import forbidden_production_resources

    # 模板根直接从包目录计算，Qt 运行库作为独立检查项报告。
    # 模板根就是包目录下的固定位置，和 desktop_qt/app.py 里的 TEMPLATE_ROOT 同一个算法。
    TEMPLATE_ROOT = package_root() / "games" / "epic7" / "templates"

    lines: list[str] = []
    failures = 0

    def record(passed: bool, title: str, detail: str) -> None:
        nonlocal failures
        if not passed:
            failures += 1
        lines.append(f"[{'通过' if passed else '失败'}] {title}：{detail}")

    header = f"{PRODUCT_NAME} {PRODUCT_VERSION} 自检"
    lines.append(header)
    lines.append(f"Python {sys.version.split()[0]}  frozen={bool(getattr(sys, 'frozen', False))}")
    lines.append(f"程序目录 {Path(sys.executable).parent}")

    # ⚠️ 数据根与模板根是**两个**目录，别复用同一个变量名：以前循环里用
    # ``root = template_root_for_backend(...)`` 覆盖了数据根，报告就写进模板目录
    # （那个 ``runtime_logs`` 不存在），OSError 又被吞掉，于是「自检通过、
    # 报告没有」——``packaging/build.py`` 的冒烟正好去数据目录取报告，必然取不到。
    data_dir = data_root()
    try:
        (data_dir / "runtime_logs").mkdir(parents=True, exist_ok=True)
        probe = data_dir / "runtime_logs" / ".self_check"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        record(True, "运行产物目录可写", str(data_dir))
    except OSError as error:
        record(False, "运行产物目录可写", f"{data_dir}：{error}")

    try:
        from PySide6.QtCore import qVersion

        record(True, "Qt 运行库", qVersion())
    except ImportError as error:
        record(False, "Qt 运行库", str(error))

    try:
        from auto_game_unified.core.adb_detection_transport import verify_adbutils_installation

        record(True, "ADB 检测通信库", verify_adbutils_installation())
    except Exception as error:
        record(False, "ADB 检测通信库", f"{type(error).__name__}: {error}")

    try:
        from auto_game_unified.core.maa_discovery import verify_installation

        record(True, "MaaFramework", verify_installation())
    except Exception as error:
        record(False, "MaaFramework", type(error).__name__)

    # ⚠️ 只写一个文本文件证明不了「诊断截图能落盘」：中文用户目录
    # （``C:\Users\张三\AppData\Local\ArkyAssistant``）下，Windows 版 OpenCV 的
    # ``imread``/``imwrite`` 按 ANSI 窄字符路径打开文件，会**静默失败**（返回
    # None/False，不抛错）。这里必须走**生产**的写图通道与模板读取通道，并把回读
    # 像素与写入前逐元素比对 —— 只看「文件存在」会被空文件蒙过去。
    try:
        record(True, "诊断图片读写", probe_image_io(data_dir, TEMPLATE_ROOT))
    except Exception as error:  # noqa: BLE001 —— 报清缺的是哪一块
        record(False, "诊断图片读写", f"{type(error).__name__}: {error}")

    if TEMPLATE_ROOT.is_dir():
        count = len(list(TEMPLATE_ROOT.rglob("*.png")))
        record(count > 0, "模板目录", f"{TEMPLATE_ROOT}（{count} 张）")
        violations = forbidden_production_resources(TEMPLATE_ROOT)
        record(not violations, "生产素材隔离", "；".join(violations) if violations else "无平台覆盖及回放目录")
    else:
        record(False, "模板目录", f"不存在：{TEMPLATE_ROOT}")

    broken: list[str] = []
    checked = 0
    paused = 0
    not_released = 0
    for route in ROUTES:
        # 暂停/下线路线不进入执行计划，不纳入发布范围的模板加载检查。
        if route.mode in PAUSED_ROUTES or route.mode in OFFLINE_ROUTES:
            paused += 1
            continue
        # 仅检查路线声明允许的后端组合，PC 专属路线不检查模拟器。
        backends = ("pc",) if route.mode in PC_ONLY_ROUTES else ("emulator", "pc")
        for backend in backends:
            # PC 没放行的路线同理：界面会拦住、命令行也不该这么跑，
            # 装配期失败关闭是**设计**（例如英雄合成缺满 SSS 判据图）。
            # 把它记成产物缺图，会让真正的缺图淹没在已知状态里。
            if backend == "pc" and route.mode not in PC_READY_ROUTES:
                not_released += 1
                continue
            checked += 1
            try:
                template_dir = template_root_for_backend(TEMPLATE_ROOT, backend)
                validate_route_templates(route.mode, template_dir)
            except Exception as error:  # noqa: BLE001 —— 报清是哪条路线加载不了
                broken.append(f"{route.label}[{backend}]：{error}")
    detail = f"{checked} 项全部可加载"
    if paused:
        detail += f"（跳过 {paused} 条暂停或已下线路线）"
    if not_released:
        detail += f"（跳过 {not_released} 条 PC 未放行路线）"
    record(not broken, "路线模板加载", detail if not broken else "；".join(broken))

    # 自检必须实例化真实 OCR 引擎，验证 config.yaml、模型与 ONNX Runtime 均可加载；
    # import 成功或文件存在不足以证明 OCR 可用。
    try:
        from auto_game_unified.core.vision_ocr import verify_ocr_installation

        verify_ocr_installation()
        record(True, "OCR 引擎", "RapidOCR 配置与模型可加载")
    except Exception as error:  # noqa: BLE001 —— 报清缺的是哪一块
        record(False, "OCR 引擎", f"{type(error).__name__}: {error}")

    def render(fail_count: int) -> str:
        return "\n".join(
            lines + [f"结果：{'通过' if fail_count == 0 else f'{fail_count} 项失败'}"]
        ) + "\n"

    report = render(failures)
    report_path = data_dir / "runtime_logs" / "self_check.txt"
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
    except OSError as error:
        # 报告写不进去就是**没通过**：调用方（构建冒烟、排障的人）只认这个文件，
        # 静默跳过等于把「没留下证据」当成「一切正常」。
        failures += 1
        lines.append(f"[失败] 自检报告写入：{report_path}：{error}")
        print(render(failures), flush=True)
        return 1
    print(report, flush=True)
    return 0 if failures == 0 else 1


def _use_utf8_stdio() -> None:
    """冻结版窗口程序不认 ``PYTHONIOENCODING``，输出按系统代码页编码。

    桌面端按 UTF-8 读子进程输出（``desktop/worker.py``），不统一就会整屏乱码；
    所以冻结时先把标准输出重设为 UTF-8。源码模式下终端自己决定编码，不动它。
    """
    if not getattr(sys, "frozen", False):
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass


def main() -> int:
    argv = sys.argv[1:]
    _use_utf8_stdio()
    if argv == ["--maa-find"]:
        from auto_game_unified.core.maa_discovery import run_finder

        return run_finder()
    if "--self-check" in argv:
        return _self_check()
    # 只认第一个参数：业务参数是界面生成的固定形状，不会把 --worker 塞到后面，
    # 这样也避免把将来的路线参数误当成分流开关删掉。
    if argv[:1] == ["--worker"]:
        from auto_game_unified.main import main as run_cli

        return run_cli(argv[1:])

    from auto_game_unified.desktop_qt.app import main as run_app

    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())
