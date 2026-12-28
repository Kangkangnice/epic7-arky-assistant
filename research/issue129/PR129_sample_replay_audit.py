"""Native-only audit, separate from timing. No source, input, or threshold substitution."""
from dataclasses import asdict, is_dataclass
from functools import wraps
from hashlib import sha256
from pathlib import Path
import json
import os
import pytest

RECORDS = []

def stable(value):
    if is_dataclass(value):
        return stable(asdict(value))
    if isinstance(value, dict):
        return {k: stable(v) for k,v in value.items()}
    if isinstance(value, (tuple, list)):
        return [stable(v) for v in value]
    if isinstance(value, Path):
        return value.name
    return value

def digest(frame):
    return {"shape": list(frame.shape), "dtype": str(frame.dtype),
            "sha256": sha256(frame.tobytes()).hexdigest()}

def append_capture(rows, row):
    if rows and all(rows[-1][k] == v for k,v in row.items()):
        rows[-1]["count"] += 1
    else:
        rows.append(dict(row, count=1))

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    from auto_game_unified import main
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.core import matcher
    from auto_game_unified.games.epic7.evidence import shop_purchase
    shop_purchase._digit_glyphs.cache_clear()
    monkeypatch = item.funcargs["monkeypatch"]
    record = {"node": item.nodeid, "captures": {}, "actual_input": [],
              "routes": [], "daily": [], "runtime": [], "templates": [],
              "business_logs": [], "exceptions": [], "craft_plans": [], "cleaned_options": [], "popup_preferences": []}
    RECORDS.append(record)
    from auto_game_unified.games.epic7 import route_options
    from auto_game_unified.games.epic7.craft_equipment import CraftEquipmentRunner

    clean = route_options.clean
    @wraps(clean)
    def clean_options(mode, values):
        result = clean(mode,values)
        if mode == "craft_equipment":
            record["cleaned_options"].append(stable(result))
        return result
    monkeypatch.setattr(route_options,"clean",clean_options)

    ctor = CraftEquipmentRunner.__init__
    @wraps(ctor)
    def constructor(self,*args,**kwargs):
        record["craft_plans"].append(stable(kwargs.get("plan")))
        return ctor(self,*args,**kwargs)
    monkeypatch.setattr(CraftEquipmentRunner,"__init__",constructor)

    preference = main._popup_preference
    @wraps(preference)
    def popup_pref(mode,params,key,default):
        result = preference(mode,params,key,default)
        if mode == "craft_equipment":
            record["popup_preferences"].append({"key":key,"value":result})
        return result
    monkeypatch.setattr(main,"_popup_preference",popup_pref)

    for name in ("capture_unguarded", "capture"):
        method = getattr(Runtime, name)
        def wrap_capture(original, label):
            @wraps(original)
            def capture(self):
                frame = original(self)
                append_capture(record["captures"].setdefault(label, []), digest(frame))
                return frame
            return capture
        monkeypatch.setattr(Runtime, name, wrap_capture(method, name))

    operation = Runtime._record_operation
    @wraps(operation)
    def record_operation(self, kind, action, parameters):
        record["actual_input"].append({"kind":kind, "action":action,
                                       **stable(parameters)})
        return operation(self, kind, action, parameters)
    monkeypatch.setattr(Runtime, "_record_operation", record_operation)

    log = Runtime.log
    @wraps(log)
    def runtime_log(self, message, **kwargs):
        # Exact business and safety outcomes; timing-dependent performance logs
        # and absolute machine paths are not business evidence.
        if any(token in message for token in ("收尾=", "停止=", "完成一轮", "资源",
                 "次已用尽", "耗尽", "领取", "购买", "扣款", "发起点击", "发起拖动",
                 "返回大厅", "段间检查=", "导航完成", "回执", "下一关入口", "未确认",
                 "管理辅助队伍", "倒计时", "拒绝", "未执行", "售出", "金币", "钻石"))                 and not any(token in message for token in ("ms", "毫秒", "耗时=", "耗时：")):
            record["business_logs"].append(message)
        return log(self,message,**kwargs)
    monkeypatch.setattr(Runtime, "log", runtime_log)

    template = matcher.register_template_source
    @wraps(template)
    def register(image, filename):
        path = Path(filename).resolve()
        if path.is_relative_to(main.ROOT):
            record["templates"].append(path.relative_to(main.ROOT).as_posix())
        return template(image, filename)
    monkeypatch.setattr(matcher,"register_template_source",register)

    build = main._build_runtime
    @wraps(build)
    def build_runtime(*args, **kwargs):
        record["runtime"].append({"args": stable(args), "backend": kwargs.get("window_backend")})
        return build(*args,**kwargs)
    monkeypatch.setattr(main,"_build_runtime",build_runtime)

    run = main.run_mode
    @wraps(run)
    def run_mode(**kwargs):
        row = {"route": kwargs["spec"].name, "backend":kwargs.get("window_backend"),
               **{k:stable(kwargs.get(k)) for k in ("params","max_cycles","start_state","dry_run","allow_resume")}}
        record["routes"].append(row)
        try:
            result = run(**kwargs)
        except BaseException as err:
            row["exception"] = type(err).__name__
            raise
        row["result"] = stable(result)
        return result
    monkeypatch.setattr(main,"run_mode",run_mode)

    daily = main._run_daily
    @wraps(daily)
    def run_daily(args, **kwargs):
        row = {"args": stable(vars(args))}
        record["daily"].append(row)
        row["result"] = daily(args,**kwargs)
        return row["result"]
    monkeypatch.setattr(main,"_run_daily",run_daily)

    outcome = yield
    if outcome.excinfo:
        record["exceptions"].append(outcome.excinfo[0].__name__)


def pytest_sessionfinish(session, exitstatus):
    path = os.environ["EPIC7_REPLAY_AUDIT"]
    Path(path).write_text(json.dumps({"exitstatus":int(exitstatus), "records":RECORDS},
                                      ensure_ascii=False, indent=2, default=str), encoding="utf-8")
