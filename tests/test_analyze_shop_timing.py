from pathlib import Path

import pytest

from auto_game_unified.tools.analyze_shop_timing import STAGES, analyze, main


def _line(t, payload):
    return f"2026-12-21 12:00:{t:02d} 模式=刷书签 {payload}"


def _phase(t, stage, candidate="800", total="1750"):
    return _line(t, f"性能阶段={stage} 结果=已确认 取图帧数=2 识别帧数=2 "
                 "取图与守卫毫秒=1000 商店识别毫秒=210 输入调用毫秒=30 "
                 f"轮询休眠毫秒=500 其他毫秒=10 首帧满足转场候选毫秒={candidate} 总毫秒={total}")


def _round(n, ends):
    return [_phase(ends - 5, STAGES[0]), _phase(ends - 3, STAGES[1]),
            _line(ends, f"业务成功=刷新 已完成={n}/5 钻石花费={3 * n}"),
            _phase(ends, STAGES[2])]


def test_excludes_first_and_last_partial_cycles(tmp_path: Path, capsys):
    lines = ["2026-12-21 12:00:01 模式=导航 页面=秘密商店 置信度=0.92 状态=转场确认",
             *_round(1, 11), *_round(2, 19), *_round(3, 29), _phase(35, STAGES[0])]
    result = analyze(lines)
    assert result["rounds"] == 2
    assert result["entry_to_last_receipt_seconds"] == 28
    assert result["median_receipt_seconds"] == 9
    assert result["p95_receipt_seconds"] == 10
    assert result["median_stages_ms"]["scroll_bottom"]["轮询休眠毫秒"] == 500
    assert "2026-" not in str(result)
    path = tmp_path / "刷书签.txt"
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    assert main([str(path)]) == 0
    assert '"rounds": 2' in capsys.readouterr().out


@pytest.mark.parametrize(("alter", "reason"), [
    (lambda x: [_line(14, "执行动作=open_purchase_confirm 尝试=1/4"), *x], "涉及购买"),
    (lambda x: [x[0] + " 输入尝试数=2", *x[1:]], "涉及重试"),
    (lambda x: [*x[:1], *x], "阶段缺失、重复或乱序"),
    (lambda x: [*x[:-1], _phase(19, STAGES[2], candidate="NaN")], "阶段计时无效"),
    (lambda x: [*x[:-1], _phase(19, STAGES[2], total="1800")], "阶段计时无效"),
    (lambda x: [*x[:-1], _phase(19, STAGES[2], candidate="1800")], "阶段计时无效"),
    (lambda x: x[:-1], "刷新回执缺少确认阶段计时"),
    (lambda x: [*x[:2], x[2].replace("花费=6", "花费=9"), x[3]], "刷新序号或钻石回执不连续"),
])
def test_excludes_incomparable_rounds(alter, reason):
    result = analyze([*_round(1, 11), *alter(_round(2, 19))])
    assert result["rounds"] == 0
    assert result["rejected"] == {reason: 1}
    assert result["entry_to_last_receipt_seconds"] is None


def test_rejects_multiple_runs():
    with pytest.raises(ValueError, match="多次运行"):
        analyze([*_round(1, 11), *_round(1, 21)])
