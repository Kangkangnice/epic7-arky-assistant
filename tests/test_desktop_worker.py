import json
import sys
import threading
from pathlib import Path
from zipfile import ZipFile

import pytest

from auto_game_unified.core.pc_window import PC_INPUT_ENV
from auto_game_unified.core.qqbot import (
    APP_ID_ENV,
    CLIENT_SECRET_ENV,
    USER_OPENID_ENV,
)
from auto_game_unified.desktop.worker import (
    RunRequest,
    WorkerController,
    WorkerEvent,
)


def test_notice_is_streamed_to_the_ui_without_a_child_process(tmp_path):
    worker = WorkerController(repo_parent=tmp_path)
    worker.notice("已跳过 1 条当前后端不可用的路线：示例路线")
    assert worker.drain_events() == [
        WorkerEvent("log", "已跳过 1 条当前后端不可用的路线：示例路线")
    ]


class FakeProcess:
    def __init__(self, exit_code=0, pid=4321):
        self.stdout = iter(["第一行\n", "第二行\n"])
        self.returncode = None
        self.exit_code = exit_code
        self.pid = pid

    def wait(self):
        self.returncode = self.exit_code
        return self.exit_code

    def poll(self):
        return self.returncode


class BlockingOutput:
    def __init__(self, release):
        self.release = release

    def __iter__(self):
        return self

    def __next__(self):
        self.release.wait(timeout=2)
        raise StopIteration


class BlockingProcess:
    def __init__(self, release):
        self.stdout = BlockingOutput(release)
        self.returncode = None

    def wait(self):
        self.returncode = 130
        return 130

    def poll(self):
        return self.returncode


class StuckProcess:
    """模拟无法读取停止信号且输出管道阻塞的进程。"""

    def __init__(self, *, release, pid=8224):
        self.stdout = BlockingOutput(release)
        self.returncode = None
        self.killed = False
        self.pid = pid

    def wait(self):
        self.returncode = 130
        return 130

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


def test_worker_builds_the_live_cli_and_streams_logs(tmp_path):
    """单条路线同样使用组合任务入口：--daily --daily-tasks story:3。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 3}))
    worker.join_reader()

    command, options = calls[0]
    assert command[1:4] == ["-u", "-m", "auto_game_unified.main"]
    assert command[command.index("--daily-tasks") + 1] == "story:3"
    assert options["cwd"] == str(tmp_path)
    events = worker.drain_events()
    assert [event.message for event in events if event.kind == "log"] == [
        "第一行",
        "第二行",
    ]
    assert events[-1] == WorkerEvent("finished", "运行完成", exit_code=0)
    assert events[-1].finished_output == ("第一行", "第二行")
    assert events[-1].finished_report is None



def test_purchase_pending_uses_structured_result_at_shared_exit_code(tmp_path):
    child = FakeProcess(exit_code=1)
    child.stdout = iter((
        "每日任务汇总：竞技场 —(待确认) ｜ 已中止：购买回执未明\n",
        "每日任务结果：竞技场 · 待确认 · 已提交购旗，未见到账\n",
    ))
    worker = WorkerController(repo_parent=tmp_path, popen=lambda *_a, **_kw: child)

    worker.start(RunRequest(("arena",), {"arena": 1}))
    worker.join_reader()

    assert worker.drain_events()[-1] == WorkerEvent("finished", "结果待确认", exit_code=1)


def test_worker_forwards_selected_window_backend(tmp_path):
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 1}, "pc"))
    worker.join_reader()

    command = calls[0][0]
    assert command[command.index("--window-backend") + 1] == "pc"


def test_worker_forwards_pc_input_mode_via_cli_and_env(tmp_path):
    """界面勾「不占用前台」时，命令行和环境变量必须一起带上 background。

    回归点：以前 CLI 的默认值 foreground 会在 ``main()`` 里反写环境变量，
    界面怎么选都跑成抢前台。
    """
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(
        RunRequest(
            ("story",), {"story": 1}, "pc", pc_input_mode="background"
        )
    )
    worker.join_reader()

    command, options = calls[0]
    assert command[command.index("--pc-input-mode") + 1] == "background"
    assert options["env"][PC_INPUT_ENV] == "background"


def test_worker_forwards_qqbot_credentials_via_env_only(tmp_path):
    """QQ 凭证只走环境变量：命令行的任何一段都不能出现 AppSecret。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )
    qqbot_env = {
        APP_ID_ENV: "APPID",
        CLIENT_SECRET_ENV: "SECRET-VALUE",
        USER_OPENID_ENV: "OPENID",
    }

    worker.start(RunRequest(("story",), {"story": 1}, qqbot=qqbot_env))
    worker.join_reader()

    command, options = calls[0]
    for name, value in qqbot_env.items():
        assert options["env"][name] == value
        assert value not in " ".join(command)


def test_worker_keeps_inherited_qqbot_env_when_ui_has_none(
    tmp_path, monkeypatch
):
    """界面上没填 ⇒ 不动子进程环境，老用户的系统环境变量继续生效。"""
    monkeypatch.setenv(APP_ID_ENV, "FROM-OS")
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 1}))
    worker.join_reader()

    assert calls[0][1]["env"][APP_ID_ENV] == "FROM-OS"


def test_worker_passes_countdown_reminder_off_only_when_disabled(tmp_path):
    """界面关掉「游戏提醒」⇒ 命令行带 ``--countdown-reminder off``；开着不传。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 1}, countdown_reminder=False))
    worker.join_reader()
    off_command = calls[0][0]
    assert off_command[off_command.index("--countdown-reminder") + 1] == "off"

    calls.clear()
    default_worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )
    default_worker.start(RunRequest(("story",), {"story": 1}))
    default_worker.join_reader()
    assert "--countdown-reminder" not in calls[0][0]


def test_worker_defaults_to_background(tmp_path):
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 1}))
    worker.join_reader()

    command, options = calls[0]
    assert command[command.index("--pc-input-mode") + 1] == "background"
    assert options["env"][PC_INPUT_ENV] == "background"


def test_worker_rejects_unknown_pc_input_mode_before_spawning(tmp_path):
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: pytest.fail("非法通道不该启动子进程"),
    )
    with pytest.raises(ValueError, match="未知 PC 输入通道"):
        worker.start(
            RunRequest(
                ("story",), {"story": 1}, "pc", pc_input_mode="backgroundd"
            )
        )


def test_worker_stop_creates_signal_file_before_process_exits(tmp_path):
    release = threading.Event()
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda *args, **kwargs: BlockingProcess(release),
    )
    worker.start(RunRequest(("hero_synthesis",), {"hero_synthesis": 1}))

    worker.request_stop()

    assert worker.stop_file is not None
    assert worker.stop_file.exists()
    release.set()
    worker.join_reader()
    assert worker.drain_events()[-1] == WorkerEvent(
        "finished", "用户停止", exit_code=130
    )


def test_force_stop_is_a_noop_when_nothing_is_running(tmp_path):
    worker = WorkerController(repo_parent=tmp_path)

    assert worker.force_stop() is False


def test_force_stop_kills_a_worker_that_never_reads_the_stop_signal(tmp_path):
    """阻塞进程不能响应协作停止；强制停止须结束进程并立即解除 running 状态。"""
    release = threading.Event()
    process = StuckProcess(release=release, pid=8224)
    log_path = tmp_path / "desktop_worker.log"
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda *args, **kwargs: process,
        log_path=log_path,
    )
    worker.start(RunRequest(("world_boss",), {"world_boss": 2}))

    worker.request_stop()

    assert worker.stop_file is not None and worker.stop_file.exists()
    assert worker.running is True, "写了停止信号不等于进程会退"
    assert worker.force_stop() is True
    assert process.killed is True
    assert worker.running is False, "强行结束后界面必须能立刻解锁"
    assert "事件=强行结束 PID=8224" in log_path.read_text(encoding="utf-8")

    release.set()
    worker.join_reader()

    # 强行结束用的是 TerminateProcess，退出码 1 与「运行失败」同码 ⇒ 靠标记区分开，
    # 否则界面上会一边说「已强行结束」、一边报「运行失败」。
    assert worker.drain_events()[-1] == WorkerEvent(
        "finished", "已强行结束", exit_code=130
    )
    assert "强行结束=是" in log_path.read_text(encoding="utf-8")


def test_worker_persists_process_exit_evidence(tmp_path):
    log_path = tmp_path / "desktop_worker.log"
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda *args, **kwargs: FakeProcess(pid=2468),
        log_path=log_path,
    )

    worker.start(RunRequest(("arena",), {"arena": 5}, "pc"))
    worker.join_reader()

    evidence = log_path.read_text(encoding="utf-8")
    assert "事件=启动 模式=每日任务(arena) 后端=pc PID=2468" in evidence
    # 「强行结束」必须**显式记否** —— 只有「是」而没有「否」的话，排查时读不出
    # 这一条到底带没带这个字段。
    assert (
        "事件=结束 PID=2468 退出码=0 停止请求=否 强行结束=否 最后输出=第二行"
        in evidence
    )


def test_worker_reports_and_persists_abnormal_exit_code(tmp_path):
    log_path = tmp_path / "desktop_worker.log"

    def spawn(*args, **kwargs):
        checkpoint = Path(kwargs["env"]["EPIC7_FAILURE_WINDOW"]).with_name("current_checkpoint.zip")
        with ZipFile(checkpoint, "w") as archive:
            archive.writestr("incident.json", json.dumps({
                "route": "arena", "error": "", "snapshot_kind": "checkpoint",
                "evidence_dir": "", "captured_at": "2026-12-11T10:00:00",
            }))
            archive.writestr("frames/checkpoint.png", b"latest arena frame")
        return FakeProcess(exit_code=23, pid=1357)

    worker = WorkerController(repo_parent=tmp_path, popen=spawn, log_path=log_path)
    worker.start(RunRequest(("arena",), {"arena": 1}, "pc"))
    worker.join_reader()

    events = worker.drain_events()
    assert events[-1] == WorkerEvent(
        "finished", "工作进程异常结束（退出码 23）", exit_code=23
    )
    evidence = log_path.read_text(encoding="utf-8")
    assert "事件=子进程输出 PID=1357 内容=第一行" in evidence
    assert (
        "事件=结束 PID=1357 退出码=23 停止请求=否 强行结束=否 最后输出=第二行"
        in evidence
    )
    report = next(event for event in events if event.kind == "report")
    with ZipFile(report.message) as archive:
        metadata_name = next(name for name in archive.namelist() if name.endswith("/report.json"))
        metadata = json.loads(archive.read(metadata_name))
        assert metadata["snapshot_kind"] == "checkpoint"
        assert metadata["failed_route"] == ""
        assert metadata["observed_route"] == "arena"
        assert metadata["frames_compressed"] is False
        assert metadata["exit_code"] == 23
        frame = next(name for name in archive.namelist() if name.endswith("/frames/checkpoint.png"))
        assert archive.read(frame) == b"latest arena frame"
    assert not list((worker.data_root / "runtime_diagnostics").rglob("*.png"))


def test_worker_rotates_evidence_log_and_discards_oldest_backup(tmp_path):
    log_path = tmp_path / "desktop_worker.log"
    worker = WorkerController(
        repo_parent=tmp_path,
        log_path=log_path,
        max_log_bytes=1,
        log_backups=2,
    )

    for message in ("第一条", "第二条", "第三条", "第四条"):
        worker._write_evidence(message)

    assert "第四条" in log_path.read_text(encoding="utf-8")
    assert "第三条" in (tmp_path / "desktop_worker.log.1").read_text(
        encoding="utf-8"
    )
    assert "第二条" in (tmp_path / "desktop_worker.log.2").read_text(
        encoding="utf-8"
    )
    assert not (tmp_path / "desktop_worker.log.3").exists()
    combined = "".join(
        path.read_text(encoding="utf-8")
        for path in (
            log_path,
            tmp_path / "desktop_worker.log.1",
            tmp_path / "desktop_worker.log.2",
        )
    )
    assert "第一条" not in combined


def test_worker_keeps_the_given_route_order(tmp_path):
    """--daily-tasks 中的路线顺序与请求一致。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("arena", "world_boss"), {}))
    worker.join_reader()

    command = calls[0][0]
    assert "--daily" in command
    assert command[command.index("--daily-tasks") + 1] == "arena,world_boss"
    assert "--mode" not in command
    assert "--max-cycles" not in command
    assert command[command.index("--window-backend") + 1] == "emulator"
    assert "--live" in command
    assert command[command.index("--confirm") + 1] == "RUN"


def test_worker_writes_cycles_into_the_task_argument(tmp_path):
    """次数跟着 ``--daily-tasks`` 走 —— 界面看到什么就写什么，出问题能原样重跑。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append(command) or FakeProcess(),
    )

    worker.start(
        RunRequest(
            ("world_boss", "knights_donation", "arena"),
            {"world_boss": 2, "knights_donation": 1, "arena": 3},
        )
    )
    worker.join_reader()

    command = calls[0]
    assert command[command.index("--daily-tasks") + 1] == (
        "world_boss:2,knights_donation:1,arena:3"
    )
    assert "--max-cycles" not in command


def test_worker_leaves_routes_without_a_given_cycle_bare(tmp_path):
    """没给次数的路线写成朴素的名字（命令行 ``--daily`` 的用法），由执行器取默认值。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append(command) or FakeProcess(),
    )

    worker.start(RunRequest(("world_boss", "arena"), {"arena": 3}))
    worker.join_reader()

    command = calls[0]
    assert command[command.index("--daily-tasks") + 1] == "world_boss,arena:3"


def test_worker_rejects_a_run_without_any_route(tmp_path):
    worker = WorkerController(repo_parent=tmp_path)

    with pytest.raises(ValueError, match="至少"):
        worker.start(RunRequest((), {}))


def test_worker_rejects_non_positive_cycles(tmp_path):
    worker = WorkerController(repo_parent=tmp_path)

    with pytest.raises(ValueError, match="正整数"):
        worker.start(RunRequest(("arena",), {"arena": 0}))


def test_worker_rejects_cycles_above_custom_maximum(tmp_path):
    worker = WorkerController(repo_parent=tmp_path)
    with pytest.raises(ValueError, match="9999"):
        worker.start(RunRequest(("shop_refresh",), {"shop_refresh": 10000}))


def test_worker_evidence_labels_the_run(tmp_path):
    log_path = tmp_path / "desktop_worker.log"
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda *args, **kwargs: FakeProcess(pid=777),
        log_path=log_path,
    )

    worker.start(RunRequest(("arena", "world_boss"), {}, "pc"))
    worker.join_reader()

    evidence = log_path.read_text(encoding="utf-8")
    assert "事件=启动 模式=每日任务(arena,world_boss) 后端=pc PID=777" in evidence


def test_worker_does_not_reuse_legacy_png_as_current_failure(tmp_path):
    root = tmp_path / "auto_game_unified"
    legacy = root / "runtime_diagnostics" / "epic7_story" / "current.png"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"old run, unrelated")
    worker = WorkerController(repo_parent=tmp_path,
                              popen=lambda *a, **kw: FakeProcess(exit_code=23))
    worker.start(RunRequest(("story",), {"story": 1}, "pc"))
    worker.join_reader()
    assert worker.latest_report is not None
    with ZipFile(worker.latest_report) as archive:
        assert not any(name.endswith(".png") for name in archive.namelist())
    assert not (root / "runtime_diagnostics" / "desktop_worker").exists()


def test_data_root_keeps_artifacts_out_of_the_install_dir(tmp_path):
    install = tmp_path / "Program Files" / "ArkyAssistant"
    data = tmp_path / "LocalAppData" / "ArkyAssistant"
    worker = WorkerController(repo_parent=install, data_root=data,
                              popen=lambda *a, **kw: FakeProcess(exit_code=1))
    worker.start(RunRequest(("story",), {"story": 1}, "pc"))
    worker.join_reader()
    assert worker.log_path == data / "runtime_logs" / "desktop_worker.log"
    assert worker.latest_report is not None
    assert worker.latest_report.parent == data / "reports"
    assert not install.exists()


def test_no_params_means_no_params_file(tmp_path: Path) -> None:
    """不带参数时命令行必须**和以前一字不差** —— 这是不返工的前提。"""
    commands: list[list[str]] = []

    def popen(command, **kwargs):
        commands.append(list(command))
        process = FakeProcess()
        process.stdout = iter([])
        return process

    worker = WorkerController(repo_parent=tmp_path, popen=popen, data_root=tmp_path)
    worker.start(RunRequest(modes=("arena",), cycles={"arena": 1}))
    worker.join_reader(timeout=2)

    assert commands
    assert "--params-file" not in commands[0]


def test_params_travel_through_a_file(tmp_path: Path) -> None:
    """参数走文件、不走命令行 —— 中文与引号不该经过命令行那一层。"""
    seen: dict[str, object] = {}

    def popen(command, **kwargs):
        index = command.index("--params-file")
        payload_path = Path(command[index + 1])
        # 读的时刻就是子进程要用的时刻：文件必须**已经**写好。
        seen["payload"] = json.loads(payload_path.read_text(encoding="utf-8"))
        seen["path"] = payload_path
        process = FakeProcess()
        process.stdout = iter([])
        return process

    worker = WorkerController(repo_parent=tmp_path, popen=popen, data_root=tmp_path)
    worker.start(
        RunRequest(
            modes=("arena",),
            cycles={"arena": 1},
            params={"arena": {"只打NPC": True}},
        )
    )
    worker.join_reader(timeout=2)

    assert seen["payload"] == {"arena": {"只打NPC": True}}
    # 文件在这一次运行的临时目录里，进程收尾后随目录一起清掉。
    assert not Path(seen["path"]).exists()


def test_frozen_worker_relaunches_the_exe_with_the_worker_flag(
    tmp_path: Path, monkeypatch
) -> None:
    """打包版以助手 exe 和 --worker 启动子进程，避免进入 GUI 入口。"""
    calls = []
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:/dist/ArkyAssistant.exe")
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 2}))
    worker.join_reader()

    command, options = calls[0]
    assert command[:2] == [r"C:/dist/ArkyAssistant.exe", "--worker"]
    assert "-m" not in command
    assert command[command.index("--daily-tasks") + 1] == "story:2"
    # 冻结子进程没有 ``-u``，输出要靠环境变量关掉缓冲，否则界面看不到进度。
    assert options["env"]["PYTHONUNBUFFERED"] == "1"


def test_source_worker_keeps_the_module_entry(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(RunRequest(("story",), {"story": 1}))
    worker.join_reader()

    command = calls[0][0]
    assert command[1:4] == ["-u", "-m", "auto_game_unified.main"]
    assert "--worker" not in command


def test_offline_probe_never_passes_live_or_daily(tmp_path: Path):
    """打包验证用的探针只带停止通道：不带 --daily / --live，绝不进游戏。"""
    calls = []
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: calls.append((command, kwargs))
        or FakeProcess(),
    )

    worker.start(
        RunRequest(("arena",), {"arena": 1}, offline_probe_seconds=2)
    )
    worker.join_reader()

    command = calls[0][0]
    assert command[command.index("--offline-probe") + 1] == "2"
    assert "--live" not in command
    assert "--daily" not in command


def test_a_failed_run_exports_a_report_and_notifies_the_ui(tmp_path: Path):
    """退出码 1 是唯一需要诊断包的一类结束。"""

    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: FakeProcess(exit_code=1),
    )

    worker.start(RunRequest(("story",), {"story": 1}, backend="pc"))
    worker.join_reader()

    reports = [event for event in worker.drain_events() if event.kind == "report"]
    assert len(reports) == 1
    assert reports[0].exit_code == 1
    assert Path(reports[0].message).is_file()
    assert Path(reports[0].message).parent.name == "reports"
    with ZipFile(reports[0].message) as archive:
        name = next(name for name in archive.namelist() if name.endswith("/desktop_worker.log"))
        assert "事件=结束 PID=4321 退出码=1" in archive.read(name).decode()


@pytest.mark.parametrize("exit_code", [0, 2, 130])
def test_other_exit_codes_leave_no_report(tmp_path: Path, exit_code: int):
    worker = WorkerController(
        repo_parent=tmp_path,
        popen=lambda command, **kwargs: FakeProcess(exit_code=exit_code),
    )

    worker.start(RunRequest(("story",), {"story": 1}))
    worker.join_reader()

    assert not [
        event for event in worker.drain_events() if event.kind == "report"
    ]


def test_worker_passes_connection_only_to_emulator(tmp_path, monkeypatch):
    from auto_game_unified.core.adb_connection import AdbConnection, CONNECTION_ENV

    config = AdbConnection.manual(str(tmp_path / "adb.exe"), "127.0.0.1:6520", 5038)
    monkeypatch.setenv(CONNECTION_ENV, "stale")
    calls = []
    worker = WorkerController(repo_parent=tmp_path, popen=lambda command, **kwargs: calls.append(kwargs) or FakeProcess())
    worker.start(RunRequest(("story",), {"story": 1}, adb_connection=config))
    worker.join_reader()
    assert AdbConnection.decode(calls[0]["env"][CONNECTION_ENV]) == config
    worker.start(RunRequest(("story",), {"story": 1}, backend="pc", adb_connection=config))
    worker.join_reader()
    assert CONNECTION_ENV not in calls[1]["env"]


def test_evidence_write_failure_does_not_hide_finished_event(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    worker = WorkerController(repo_parent=tmp_path, log_path=blocked / "run.log")
    worker._process = FakeProcess(exit_code=1)
    worker._read_output()
    events = worker.drain_events()
    assert sum("桌面日志写入失败" in event.message for event in events) == 1
    assert any(event.kind == "finished" and event.exit_code == 1 for event in events)
    blocked.unlink()
    worker._write_evidence("恢复后的记录")
    assert (blocked / "run.log").is_file()
    assert any("桌面日志写入恢复" in event.message for event in worker.drain_events())


@pytest.mark.parametrize("exit_code,kind", [(0, "completed"), (130, "stopped")])
def test_worker_publishes_latest_snapshot_without_failure_event(tmp_path, exit_code, kind):
    def spawn(command, **kwargs):
        incident = Path(kwargs["env"]["EPIC7_FAILURE_WINDOW"]).with_name("latest_run.zip")
        with ZipFile(incident, "w") as archive:
            archive.writestr("incident.json", json.dumps({
                "route": "story", "error": "", "evidence_dir": "", "snapshot_kind": kind,
            }))
        return FakeProcess(exit_code=exit_code)

    worker = WorkerController(repo_parent=tmp_path, popen=spawn)
    for _ in range(2):
        worker.start(RunRequest(("story",), {"story": 1}))
        worker.join_reader()
        assert worker.latest_report is not None
        with ZipFile(worker.latest_report) as archive:
            name = next(name for name in archive.namelist() if name.endswith("/report.json"))
            report = json.loads(archive.read(name))
        assert report["report_kind"] == "latest_run"
        assert report["snapshot_kind"] == kind
        assert report["observed_route"] == "story"
        assert report["failed_route"] == ""
        assert report["exit_code"] == exit_code
        assert not any(event.kind == "report" for event in worker.drain_events())
        assert len(list((worker.data_root / "reports").glob("E7-latest-*.zip"))) == 1


def test_force_stop_keeps_checkpoint_without_reporting_failure(tmp_path):
    release = threading.Event()
    process = StuckProcess(release=release)

    def spawn(*args, **kwargs):
        checkpoint = Path(kwargs["env"]["EPIC7_FAILURE_WINDOW"]).with_name("current_checkpoint.zip")
        with ZipFile(checkpoint, "w") as archive:
            archive.writestr("incident.json", json.dumps({
                "route": "story", "error": "", "snapshot_kind": "checkpoint", "evidence_dir": "",
            }))
            archive.writestr("frames/checkpoint.png", b"checkpoint")
        return process

    worker = WorkerController(repo_parent=tmp_path, popen=spawn)
    worker.start(RunRequest(("story",), {"story": 1}))
    worker.request_stop()
    assert worker.force_stop()
    release.set()
    worker.join_reader()
    assert worker.latest_report is not None
    with ZipFile(worker.latest_report) as archive:
        metadata = json.loads(archive.read(next(
            name for name in archive.namelist() if name.endswith("/report.json")
        )))
        assert metadata["report_kind"] == "latest_run"
        assert metadata["snapshot_kind"] == "forced_stop"
        assert metadata["source_snapshot_kind"] == "checkpoint"
        assert metadata["failed_route"] == ""
    assert not any(event.kind == "report" for event in worker.drain_events())


def test_blacksmith_hours_reach_runner_from_session(tmp_path):
    from auto_game_unified.desktop import session
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.games.epic7.modes import get_mode
    from auto_game_unified.main import _load_params
    from unittest.mock import Mock

    seen = []
    def popen(command, **kwargs):
        params = _load_params(command[command.index("--params-file") + 1], ["blacksmith"])
        seen.append(get_mode("blacksmith").runner_options(tmp_path, False, params["blacksmith"]))
        process = FakeProcess()
        process.stdout = iter([])
        return process

    for hours in (3, 5, 0):
        path = session.session_path(tmp_path)
        session.save(path, session.SessionState(selection=("blacksmith",),
                     params={"blacksmith": {"hours": hours}}))
        worker = WorkerController(repo_parent=tmp_path, popen=popen, data_root=tmp_path)
        controller = DesktopController(worker=worker)
        controller.apply_session(session.load(path))
        controller.preflight_report = Mock(can_start=True, adb_connection=None)
        controller.start()
        worker.join_reader(timeout=2)
    assert seen == [{"duration_seconds": 10800}, {"duration_seconds": 18000}, {}]


def test_worker_forwards_only_current_telemetry_context(tmp_path, monkeypatch):
    import json
    from auto_game_unified.core.telemetry_poc import CONTEXT_ENV

    monkeypatch.setenv(CONTEXT_ENV, '{"pc_client":"stove"}')
    calls = []
    worker = WorkerController(repo_parent=tmp_path, popen=lambda *a, **kw: (
        calls.append(kw["env"]) or FakeProcess()
    ))
    worker.start(RunRequest(("story",), {"story": 1}, "pc"))
    worker.join_reader()
    assert CONTEXT_ENV not in calls[-1]
    worker.start(RunRequest(("story",), {"story": 1}, "pc",
                            telemetry_context={"pc_client": "steam"}))
    worker.join_reader()
    assert json.loads(calls[-1][CONTEXT_ENV]) == {"pc_client": "steam"}
