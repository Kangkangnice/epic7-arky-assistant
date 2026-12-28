"""Native-only audit, separate from timing. No source, input, or threshold substitution."""
from dataclasses import asdict, is_dataclass, fields
from collections import OrderedDict
from collections.abc import Mapping
from enum import Enum
import numpy as np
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
    # Cold construction on every actual route: warm registration order is not factory identity.
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    monkeypatch.setattr(matcher, "_MATCH_CACHE", OrderedDict())
    record = {"node": item.nodeid, "captures": {}, "actual_input": [],
              "routes": [], "daily": [], "runtime": [], "templates": [],
              "business_logs": [], "exceptions": [], "timeline": [], "arena_construction": [], "arena_actions": [], "arena_commits": []}
    RECORDS.append(record)
    from auto_game_unified.games.epic7.arena import ArenaStateMachine

    def fingerprint(v):
        if isinstance(v,np.ndarray):
            return digest(v)
        if isinstance(v,Enum):
            return v.value
        if is_dataclass(v):
            return {f.name:fingerprint(getattr(v,f.name)) for f in fields(v)}
        if isinstance(v,Mapping):
            return {str(k):fingerprint(x) for k,x in sorted(v.items(),key=lambda kv:str(kv[0]))}
        if isinstance(v,(tuple,list)):
            return [fingerprint(x) for x in v]
        if isinstance(v,(str,int,float,bool)) or v is None:
            return v
        if isinstance(v,Path):
            return v.as_posix()
        if callable(v):
            return getattr(v,"__qualname__",type(v).__name__)
        if hasattr(v,"__dict__"):
            return {"class":type(v).__name__,"fields":fingerprint(vars(v))}
        return str(v)

    constructor=ArenaStateMachine.__init__
    @wraps(constructor)
    def machine_init(self,*args,**kwargs):
        result=constructor(self,*args,**kwargs)
        # Constructor assignment of choice can differ; both real entry
        # wrappers set max before first observation. Audit that below.
        record["arena_construction"].append({
            "class":type(self).__name__,"state":fingerprint(self.state),
            "templates":fingerprint(self.templates),"regions":fingerprint(self._REGIONS),
            "thresholds":fingerprint(self._THRESHOLDS),
            "opponent_filter":fingerprint(self.opponent_filter),
            "initial_cycles":self.completed_cycles
        })
        return result
    monkeypatch.setattr(ArenaStateMachine,"__init__",machine_init)

    nxt=ArenaStateMachine.next_action
    @wraps(nxt)
    def next_action(self,screen):
        row={"screen":digest(screen),"state":fingerprint(self.state),
             "cycles":self.completed_cycles,"choice":fingerprint(self.choose_opponent)}
        try:
            value=nxt(self,screen)
        except BaseException as error:
            row["error"]=[type(error).__name__,str(error)]
            record["arena_actions"].append(row)
            raise
        row["value"]=fingerprint(value)
        row["result_state"]=fingerprint(self.state)
        record["arena_actions"].append(row)
        return value
    monkeypatch.setattr(ArenaStateMachine,"next_action",next_action)

    commit=ArenaStateMachine.commit
    @wraps(commit)
    def commit_action(self,action,target):
        row={"state":fingerprint(self.state),"action":fingerprint(action),"target":fingerprint(target)}
        value=commit(self,action,target)
        row["result_state"]=fingerprint(self.state)
        row["cycles"]=self.completed_cycles
        record["arena_commits"].append(row)
        return value
    monkeypatch.setattr(ArenaStateMachine,"commit",commit_action)

    for name in ("capture_unguarded", "capture"):
        method = getattr(Runtime, name)
        def wrap_capture(original, label):
            @wraps(original)
            def capture(self):
                frame = original(self)
                frame_digest = digest(frame)
                append_capture(record["captures"].setdefault(label, []), frame_digest)
                record["timeline"].append({"capture":label, **frame_digest})
                return frame
            return capture
        monkeypatch.setattr(Runtime, name, wrap_capture(method, name))

    operation = Runtime._record_operation
    @wraps(operation)
    def record_operation(self, kind, action, parameters):
        item = {"kind":kind, "action":action, **stable(parameters)}
        record["actual_input"].append(item)
        record["timeline"].append({"input":item})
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
            row["exception_message"] = str(err)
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
