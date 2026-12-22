"""Summarize steady secret-shop rounds from one UTF-8 runtime log (read only)."""

from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

STAGES = ("scroll_bottom", "open_refresh_confirm", "confirm_refresh")
METRICS = ("取图与守卫毫秒", "商店识别毫秒", "输入调用毫秒", "轮询休眠毫秒", "其他毫秒", "总毫秒")
CANDIDATE = "首帧满足转场候选毫秒"
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
RECEIPT = re.compile(r"业务成功=刷新 已完成=(\d+)/(\d+) 钻石花费=(\d+)")
PURCHASE_RECORDS = frozenset(("open_purchase_confirm", "confirm_purchase"))


def _fields(line):
    return dict(field.split("=", 1) for field in line.split() if "=" in field)


def _timing(fields):
    if fields.get("结果") != "已确认":
        raise ValueError("阶段未确认")
    numbers = {key: Decimal(fields[key]) for key in (*METRICS, CANDIDATE)}
    if any(not v.is_finite() or v < 0 for v in numbers.values()):
        raise ValueError("阶段耗时无效")
    if numbers[CANDIDATE] > numbers["总毫秒"]:
        raise ValueError("首个候选时间超过阶段总耗时")
    if abs(sum(numbers[k] for k in METRICS[:-1]) - numbers["总毫秒"]) > Decimal("0.3"):
        raise ValueError("阶段耗时合计不符")
    return numbers


def analyze(lines):
    previous = last = None
    phases, rejected, rounds = [], Counter(), []
    purchase = False
    parsed = 0
    entry = None
    summaries = 0
    for line in lines:
        stamp = STAMP.match(line)
        when = datetime.fromisoformat(stamp[0]) if stamp else None
        if "模式=导航 页面=秘密商店 " in line and " 状态=转场确认" in line and last is None:
            entry = when
        _, sep, payload = line.partition("模式=刷书签 ")
        if not sep:
            continue
        fields = _fields(payload)
        if payload.startswith("本轮汇总 "):
            summaries += 1
        if payload.startswith("流程统计=记为购买 ") or fields.get("执行动作") in PURCHASE_RECORDS:
            purchase = True
        if payload.startswith("性能阶段=") and fields.get("性能阶段") in STAGES:
            phases.append(fields)
            if fields["性能阶段"] != "confirm_refresh":
                continue
            if last is None or parsed == last[0]:
                rejected["确认阶段未关联刷新回执"] += 1
                phases.clear()
                continue
            parsed = last[0]
            if previous is not None:
                seq, target, spent, ended = last
                old_seq, old_target, old_spent, started = previous
                if seq != old_seq + 1 or target != old_target or spent - old_spent != 3:
                    rejected["刷新序号或钻石回执不连续"] += 1
                elif purchase:
                    rejected["涉及购买"] += 1
                elif [item["性能阶段"] for item in phases] != list(STAGES):
                    rejected["阶段缺失、重复或乱序"] += 1
                elif any(p.get("输入尝试数", "1") != "1" for p in phases):
                    rejected["涉及重试"] += 1
                elif started is None or ended is None or ended < started:
                    rejected["回执时间缺失或倒序"] += 1
                else:
                    try:
                        values = {stage: _timing(item) for stage, item in zip(STAGES, phases, strict=True)}
                    except (KeyError, InvalidOperation, ValueError):
                        rejected["阶段计时无效"] += 1
                    else:
                        rounds.append({"receipt_seconds": (ended - started).total_seconds(), "stages_ms": values})
            phases.clear()
            purchase = False
        elif receipt := RECEIPT.match(payload):
            seq, target, spent = map(int, receipt.groups())
            if seq < 1 or seq > target or (last is not None and seq <= last[0]):
                raise ValueError("刷新序号无效或日志含多次运行，请分开分析")
            if last is not None and parsed != last[0]:
                rejected["刷新回执缺少确认阶段计时"] += 1
                phases.clear()
                purchase = False
            previous, last = last, (seq, target, spent, when)
    if summaries > 1:
        raise ValueError("日志含多次运行，请分开分析")
    if last is not None and parsed != last[0]:
        rejected["刷新回执缺少确认阶段计时"] += 1
    measured = {
        stage: {metric: float(median(r["stages_ms"][stage][metric] for r in rounds))
                for metric in (*METRICS, CANDIDATE)}
        for stage in STAGES
    } if rounds else {}
    return {
        "last_receipt": last[0] if last else None,
        "entry_to_last_receipt_seconds": (last[-1] - entry).total_seconds()
        if entry and last and last[-1] and last[-1] >= entry else None,
        "rounds": len(rounds),
        "rejected": dict(rejected),
        "median_receipt_seconds": median(r["receipt_seconds"] for r in rounds) if rounds else None,
        "p95_receipt_seconds": sorted(r["receipt_seconds"] for r in rounds)[ceil(.95 * len(rounds)) - 1]
        if rounds else None,
        "median_stages_ms": measured,
        "receipt_resolution_seconds": 1,
    }


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.log.open(encoding="utf-8-sig") as lines:
            result = analyze(lines)
    except (OSError, UnicodeError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["rounds"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
