"""读取失败诊断包，打印一页结论。

用法：

    python -m auto_game_unified.tools.triage_report <诊断包.zip>

只读压缩包，不解压到磁盘。输出面向维护者与自动化处理：版本、退出码、失败
路线、失败动作、各锚点分数与阈值、画面与日志位置。阅读顺序的完整说明在包内
``investigate.md``。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="triage_report",
        description="读取失败诊断包并打印一页结论。",
    )
    parser.add_argument("archive", type=Path, help="诊断包路径（E7-*.zip）")
    args = parser.parse_args(argv)
    if not args.archive.is_file():
        print(f"找不到诊断包：{args.archive}")
        return 2
    try:
        with ZipFile(args.archive) as archive:
            names = archive.namelist()
            if any(name.endswith('/report.json') or name == 'report.json' for name in names):
                report = _load_report(archive)
                output = _render(report)
                if report.get("environment_evidence"):
                    report_name = next(name for name in names
                                       if name.endswith("/report.json") or name == "report.json")
                    output += "\n\n" + _render_environment(
                        archive, report, report_name.removesuffix("report.json"),
                    )
                missing = _missing_evidence(archive, report)
                if missing:
                    output += "\n证据完整性：存在未找到的引用（不能据此判定识别失败）\n"
                    output += "\n".join(f"  缺失 {name}" for name in missing)
            else:
                output = _render_environment(archive)
    except (OSError, ValueError, BadZipFile, RuntimeError, RecursionError, TypeError, AttributeError, KeyError) as error:
        print(f"读取失败：{error}")
        return 2
    print(output)
    return 0


def _load_report(archive: ZipFile) -> dict:
    names = archive.namelist()
    target = next(
        (name for name in names if name.endswith("/report.json") or name == "report.json"), None
    )
    if target is None:
        raise ValueError("包内没有 report.json")
    payload = _read_object(archive, target, limit=4 * 1024 * 1024)
    if not isinstance(payload, dict):
        raise ValueError("report.json 不是对象")
    return payload


def _missing_evidence(archive: ZipFile, report: dict) -> list[str]:
    names = set(archive.namelist())
    target = next(name for name in names if name.endswith("/report.json") or name == "report.json")
    prefix = target.removesuffix("report.json")
    missing: list[str] = []

    def check(folder: str, name: object) -> None:
        if isinstance(name, str) and name and folder + name not in names:
            missing.append(folder + name)

    for name in [*(report.get("frames") or []), *(report.get("logs") or [])]:
        check(prefix, name)
    for operation in report.get("operations") or []:
        check(prefix, operation.get("image"))
    for item in report.get("additional_incidents") or []:
        path = item.get("path")
        if item.get("status") != "captured" or not isinstance(path, str):
            continue
        check(prefix, path)
        if prefix + path not in names:
            continue
        incident = _read_object(archive, prefix + path, limit=4 * 1024 * 1024)
        folder = prefix + path.removesuffix("incident.json")
        for name in incident.get("files") or []:
            check(folder, name)
        for operation in incident.get("operations") or []:
            check(folder, operation.get("image"))
    return sorted(set(missing))


def _read_object(archive: ZipFile, name: str, *, limit: int = 256 * 1024) -> dict:
    entry = archive.getinfo(name)
    if entry.file_size > limit:
        raise ValueError(f"条目过大：{name}")
    data = archive.read(entry)
    if len(data) > limit:
        raise ValueError(f"条目过大：{name}")
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError(f"条目不是 JSON 对象：{name}")
    return payload


def _command_timing_lines(events: list, *, truncated: bool) -> list[str]:
    """Aggregate recorded command costs only; absent or truncated evidence is not zero."""
    groups: dict[str, list[int]] = {}
    missing = 0
    for event in events[:200]:
        if not isinstance(event, dict):
            continue
        kind = event.get("event")
        if kind in ("adb_command_result", "adb_command_exception"):
            label = "ADB / " + _clip(event.get("command"), 60)
        elif kind in ("vendor_query_result", "vendor_query_failed"):
            label = "厂商查询 / " + _clip(event.get("executable"), 60)
        else:
            continue
        duration = event.get("duration_ms")
        if not isinstance(duration, int) or isinstance(duration, bool) or duration < 0:
            missing += 1
            continue
        groups.setdefault(label, []).append(duration)
    if not groups and not missing and not truncated:
        return []
    lines = ["  命令耗时汇总（已记录值，不等于检测总耗时）："]
    for label, times in sorted(groups.items(), key=lambda row: (-sum(row[1]), row[0])):
        lines.append(f"    {label}：{len(times)} 次，累计 {sum(times)} ms，最长 {max(times)} ms")
    if missing or truncated:
        lines.append(f"    统计不完整：{missing} 条命令事件缺少有效耗时"
                     + ("；事件记录有截断" if truncated else ""))
    lines.append("    未计入未单独测量的发现、解析、写盘与其他开销。")
    return lines


def _render_environment(archive: ZipFile, metadata: dict | None = None, prefix: str = "") -> str:
    names = {name.removeprefix(prefix) for name in archive.namelist() if name.startswith(prefix)}
    if metadata is None:
        if "metadata.json" not in names:
            raise ValueError("包内没有 report.json 或 metadata.json")
        metadata = _read_object(archive, prefix + "metadata.json")
    if metadata.get("report_kind") == "legacy_migration":
        return ("历史诊断归档（非本次运行现场）\n"
                + f"归档文件 {len(metadata.get('files', []))} 项，"
                + f"按保留策略省略 {len(metadata.get('omitted_entries', []))} 项。\n"
                + "请按 legacy/ 内的原始路径及发生时间单独核对，不能据此判定当前故障。")
    lines = ["环境诊断包", f"导出时版本 {_clip(metadata.get('product_version'), 80)}",
             "导出身份不代替故障发生时身份。"]
    evidence_status = metadata.get("environment_evidence")
    if isinstance(evidence_status, dict):
        labels = {"absent": "不存在", "oversize": "超过大小上限",
                  "invalid": "结构无效", "unreadable": "读取失败", "omitted_capacity": "容量省略"}
        for backend in ("emulator", "pc"):
            for kind in ("failure", "latest"):
                name = f"environment/environment-{backend}-{kind}.json"
                state = evidence_status.get(name)
                if isinstance(state, str) and state in labels and state != "absent":
                    lines.append(f"证据缺口：{name} · {labels[state]}")
                elif state == "available" and name not in names:
                    lines.append(f"证据缺口：{name} · 清单标记存在但包内缺失")
    seen: set[str] = set()
    for backend in ("emulator", "pc"):
        for kind in ("failure", "latest"):
            name = f"environment/environment-{backend}-{kind}.json"
            if name not in names:
                continue
            report = _read_object(archive, prefix + name)
            if report.get("schema_version") != 1:
                lines.append(f"{name}：未知报告结构，需人工核对")
                continue
            detection_id = report.get("detection_id")
            if isinstance(detection_id, str) and detection_id:
                if detection_id in seen:
                    continue
                seen.add(detection_id)
            build = report.get("build_identity")
            build = build if isinstance(build, dict) else {}
            lines.extend(["", f"{backend} / {kind} / 检测 {_clip(detection_id, 80)}",
                          f"发生时间 {_clip(report.get('started_at'), 80)}",
                          f"发生时软件版本 {_clip(build.get('product_version') or '未知', 80)}",
                          f"状态 {_clip(report.get('status'), 40)} · 错误 {_clip(report.get('error_code'), 40)}",
                          f"最后阶段 {_clip(report.get('last_stage'), 80)} · 耗时 {_clip(report.get('elapsed_ms'), 30)} ms"])
            events = report.get("events")
            if isinstance(events, list):
                lines.extend(_command_timing_lines(
                    events, truncated=bool(report.get("omitted_events")) or len(events) > 200,
                ))
                for event in events[:200]:
                    if not isinstance(event, dict):
                        continue
                    fields = {key: event[key] for key in (
                        "event", "stage", "error_code", "state", "package", "source",
                        "executable", "command", "returncode", "exception_type", "client",
                        "process", "title", "identity_admitted", "count", "width", "height",
                        "window_class", "minimized", "maximized", "device", "candidate",
                        "before", "after", "before_reference",
                        "available", "expected", "matches", "server_port", "duration_ms",
                        "numeric_pid_count", "reason", "version", "confirmed", "fallback_count",
                    ) if key in event}
                    if event.get("event") == "pc_wgc_start":
                        fields.update({key: event[key] for key in (
                            "phase", "attempt", "result", "native_status", "native_source",
                            "native_type", "retry_planned", "required_backend", "target",
                            "cursor_capture", "draw_border", "os_version",
                        ) if key in event})
                    lines.append("  " + _clip(json.dumps(fields, ensure_ascii=False), 500))
            if report.get("omitted_events"):
                lines.append("证据有截断；未记录步骤不能当作已通过。")
            if report.get("status") == "incomplete":
                lines.append("检测未记录结束，不可判定通过。")
    if not seen:
        lines.extend(["无可关联检测编号的结构化现场；按旧包/证据不足处理。",
                      "不能仅凭错误文案确定设备身份、版本或根因。"])
    lines.append("环境日志（按实际时间核对，重试次数不等于用户数）：")
    for name in ("logs/desktop_preflight.log.1", "logs/desktop_preflight.log"):
        if name in names:
            if archive.getinfo(prefix + name).file_size > 256 * 1024:
                lines.append(f"  {name}：超过读取上限，需人工核对")
                continue
            raw = archive.read(prefix + name)
            if len(raw) > 256 * 1024:
                lines.append(f"  {name}：超过读取上限，需人工核对")
                continue
            records = raw.decode("utf-8", "replace").splitlines()
            lines.append(f"  {name}：{len(records)} 行，末尾 12 行")
            lines.extend("    " + _clip(row, 500) for row in records[-12:])
    lines.append("下一步：按发生时构建核对实际源码；缺少证据先补采，不修改视觉阈值或猜测根因。")
    return "\n".join(lines)


def _render(report: dict) -> str:
    failure = report.get("failure") or {}
    if not isinstance(failure, dict):
        raise ValueError("failure 字段无效")
    lines = [
        f"诊断包 {report.get('short_code', '-')}",
        (
            f"版本 {report.get('product_version', '-')}"
            f" · 后端 {report.get('backend', '-')}"
            f" · 输入 {report.get('pc_input_mode', '-')}"
        ),
        (
            f"退出码 {report.get('exit_code', '-')}"
            f" · 最近运行路线 {report.get('observed_route') or '未记录'}"
            if report.get("report_kind") == "latest_run" else
            f"退出码 {report.get('exit_code', '-')}"
            f" · 失败路线 {report.get('failed_route') or '未判定'}"
        ),
        (
            f"失败动作 {failure.get('action') or '-'}"
            f" · 来源 {failure.get('source') or '-'}"
            f" · 目标 {_targets(failure.get('targets'))}"
        ),
        (
            f"结论 {failure.get('conclusion') or '-'}"
            f" · 尝试 {failure.get('attempt') if failure.get('attempt') is not None else '-'}"
        ),
    ]
    if failure.get("evidence_dir"):
        lines.append(f"证据目录 {failure['evidence_dir']}")
    if report.get("first_error"):
        lines.append(f"首个故障 {report['first_error']}")
        lines.append(f"截帧时机 {report['window_reason']}")
    lines.append(f"最后输出 {_clip(report.get('last_output'), 160)}")
    for item in report.get("additional_incidents") or []:
        if item.get("status") == "captured":
            lines.append(f"其他故障 {_clip(item.get('route'), 80)} · "
                         f"{_clip(item.get('error'), 160)} · {item.get('path', '-')}")
        else:
            lines.append(f"其他故障 证据读取失败 · {_clip(item.get('error_type'), 80)}")
    for item in report.get("omitted_entries") or []:
        lines.append(f"容量省略 {_clip(item.get('path'), 180)}")
    for item in report.get("session_omitted_entries") or []:
        lines.append(f"临时容量省略 {_clip(item.get('path'), 180)}")
    for name in report.get("memory_omitted_entries") or []:
        lines.append(f"内存容量省略 {_clip(name, 180)}")
    if report.get("snapshot_kind") == "checkpoint":
        lines.append(f"崩溃兜底检查点 {_clip(report.get('captured_at'), 80)} · "
                     f"观察路线 {_clip(report.get('observed_route'), 80)}（非故障瞬间）")
    lines.append("")
    lines.append("识别分数")
    scores = report.get("top_scores") or []
    if not scores:
        lines.append("  无可展示的识别分数")
    for row in scores:
        score = _num(row.get("score"))
        threshold = _num(row.get("threshold"))
        passed = _passes(row)
        relation = "??" if passed is None else (">=" if passed else "< ")
        observed = row.get("observed")
        truth = row.get("truth")
        if truth in {"PRESENT", "ABSENT", "UNKNOWN"}:
            state = {"PRESENT": "observed", "ABSENT": "miss    ", "UNKNOWN": "unknown "}[truth]
        elif observed is True:
            state = "observed"
        elif observed is False and passed is not None:
            state = "miss    "
        else:
            state = "unknown "
        lines.append(
            f"  {score} {relation} {threshold}  {state}  {row.get('atom', '-')}"
        )
    lines.append("")
    lines.append("运行时实际识别（末20条，完整记录见 report.json）")
    trace = report.get("recognition_trace") or []
    if not trace:
        lines.append("  无运行时识别记录")
    for event in trace[-20:]:
        if isinstance(event, dict):
            lines.append("  " + _recognition_line(event))
    lines.append("")
    lines.append("操作记录")
    for item in report.get("operations") or []:
        measurements = item.get("same_frame_measurements") or []
        lines.append(f"  #{item.get('operation', '-')} {_clip(item.get('action'), 100)} "
                     f"· {item.get('frame_relation', '-')} · {item.get('image') or '无图'}"
                     f" · 同帧测量 {len(measurements)} 条（不等同决策依据）")
        for event in measurements[-3:]:
            if isinstance(event, dict):
                lines.append("    " + _recognition_line(event))
    lines.append("")
    lines.append("画面")
    for name in report.get("frames") or []:
        lines.append(f"  {name}")
    if not report.get("frames"):
        lines.append("  无")
    lines.append("")
    lines.append("日志")
    for name in report.get("logs") or []:
        lines.append(f"  {name}")
    if not report.get("logs"):
        lines.append("  无")
    if report.get("frames_compressed"):
        lines.append("")
        lines.append("说明 帧已转为 JPG，尺寸不变")
    if report.get("note"):
        lines.append(f"说明 {report['note']}")
    return "\n".join(lines)


def _recognition_line(event: dict) -> str:
    details = event.get("details") or {}
    if not isinstance(details, dict):
        details = {}
    return (f"帧={event.get('frame')} {_clip(event.get('name'), 100)} "
            f"方法={_clip(event.get('method'), 40)} "
            f"分数={_num(event.get('score')).strip()} 阈值={_num(event.get('threshold')).strip()} "
            f"结果={_clip(event.get('result'), 40)} "
            f"模板={_clip(details.get('template'), 120)} "
            f"拒绝={_clip(details.get('rejection'), 80)}")


def _targets(value: object) -> str:
    if isinstance(value, (list, tuple)) and value:
        return "/".join(str(item) for item in value)
    return "-"


def _num(value: object) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.3f}"
    return "  -  "


def _passes(row: dict) -> bool | None:
    score = row.get("score")
    threshold = row.get("threshold")
    if isinstance(score, (int, float)) and isinstance(threshold, (int, float)):
        return score >= threshold
    return None


def _clip(value: object, limit: int) -> str:
    text = str(value or "-").strip().replace("\n", " ")
    return text if len(text) <= limit else f"{text[:limit]}..."


if __name__ == "__main__":
    sys.exit(main())
