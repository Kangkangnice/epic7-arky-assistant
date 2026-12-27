"""Structured usage statistics for release builds and isolated maintainer verification."""
from __future__ import annotations

import json
import os
import queue
import re
import sqlite3
import sys
import threading
from functools import wraps
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit

CN = timezone(timedelta(hours=8))
URL_RE = re.compile(r"https://arky-poc-[a-z0-9-]{1,48}\.cn-(?:hangzhou|shanghai|beijing)\.log\.aliyuncs\.com/logstores/telemetry-poc/track")
PRODUCTION_ENDPOINT = "https://arky-poc-k6m9r2.cn-hangzhou.log.aliyuncs.com/logstores/telemetry-poc/track"
PRODUCTION_SCOPE = "production"
ID_RE = re.compile(r"[0-9a-f]{32}")
ROUTES = frozenset("arena story expedition tower repeat side_story moonlight_theater hero_synthesis shop_refresh activity_story blacksmith world_boss knights_donation labyrinth_stone sanctuary achievement pet_adoption penguin_purchase craft_equipment community".split())
BRANDS = frozenset("mumu ldplayer bluestacks nox memu androws avd".split())
PC_CLIENTS = frozenset({"steam", "stove"})
SERVER_GROUPS = frozenset({"cn", "overseas"})
CONTEXT_ENV = "ARKY_TELEMETRY_CONTEXT"
ENV_CODE = re.compile(r"ENV-(?:ADB|CAP|DPI|GAME|PC|SYS)-\d{3}|ENV-(?:ADB|PC)-INIT|ENV-UNKNOWN")
MAX_ROWS = 256
MAX_BATCH = 32
MAX_BODY = 16384
MAX_CLOSE_WAIT = 0.20
_SESSION: Session | None = None
_SESSION_LOCK = threading.Lock()


def _best_effort(func):
    """Telemetry failures are never business failures."""
    @wraps(func)
    def guarded(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception:
            return None
    return guarded


def _id() -> str:
    return uuid.uuid4().hex


def _day() -> str:
    return datetime.now(CN).date().isoformat()


def _post(endpoint: str, body: bytes) -> bool:
    url = urlsplit(endpoint)
    if url.hostname is None:
        return False
    connection_type: type[HTTPConnection]
    if url.scheme == "https":
        connection_type = HTTPSConnection
    elif url.scheme == "http" and url.hostname == "127.0.0.1":
        # The localhost transport is only used by the isolated regression.
        connection_type = HTTPConnection
    else:
        return False
    connection = connection_type(url.hostname, port=url.port, timeout=3)
    try:
        connection.request("POST", url.path, body=body, headers={
            "Content-Type": "application/json", "x-log-apiversion": "0.6.0",
            "x-log-bodyrawsize": str(len(body)),
        })
        # No implicit redirects or retries. SLS may append duplicates after a lost ACK;
        # the event ID remains unchanged for query-time deduplication.
        with connection.getresponse() as response:
            return response.status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def _config(root: Path | None = None) -> tuple[str, str] | None:
    """Release builds collect after the updated notice is accepted; tests are isolated."""

    if root is None:
        from auto_game_unified.core.data_paths import data_root
        root = data_root()
    profile = root / "telemetry-test" / "deployment.json"
    try:
        if profile.stat().st_size > 4096:
            return None
        payload = json.loads(profile.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not payload.keys() <= {
            "schema", "enabled", "endpoint", "deployment_id", "expires_at"
        }:
            return None
        if payload.get("schema") != 1 or payload.get("enabled", True) is not True:
            return None
        endpoint = payload["endpoint"]
        deployment_id = payload["deployment_id"]
        expiry = datetime.fromisoformat(payload["expires_at"])
        now = datetime.now(timezone.utc)
        if expiry.tzinfo is None or not now < expiry <= now + timedelta(days=1):
            return None
        if not isinstance(endpoint, str) or not isinstance(deployment_id, str):
            return None
        if not URL_RE.fullmatch(endpoint) or not ID_RE.fullmatch(deployment_id):
            return None
        return endpoint, deployment_id
    except FileNotFoundError:
        # Only actual packaged releases collect automatically. CI, development
        # source, and fixture executions never enter the real statistics.
        if not getattr(sys, "frozen", False) or os.environ.get("CI"):
            return None
        from auto_game_unified.desktop.onboarding import has_consent
        return (PRODUCTION_ENDPOINT, PRODUCTION_SCOPE) if has_consent(root) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _dimensions(backend: str, values: dict[str, str]) -> dict[str, str]:
    """Only transfer verified coarse enums; never transfer an emulator/device identity."""
    brand = values.get("brand", "unknown")
    client = values.get("pc_client", "unknown")
    region = values.get("server_group", "unknown")
    return {
        "brand": brand if backend == "emulator" and brand in BRANDS else "unknown",
        "pc_client": client if backend == "pc" and client in PC_CLIENTS else "unknown",
        "server_group": region if region in SERVER_GROUPS else "unknown",
    }


def request_context(backend: str, report: Any, *, root: Path | None = None) -> dict[str, str]:
    """Read already-confirmed preflight metadata without discovering or probing again."""
    try:
        if _config(root) is None or report is None:
            return {}
        return _dimensions(backend, {
            "brand": getattr(report, "brand", ""),
            "pc_client": getattr(report, "pc_client", ""),
            "server_group": getattr(report, "emulator_region", "") or "",
        })
    except Exception:
        return {}


def _encode(rows: list[dict[str, str]]) -> bytes:
    return json.dumps({"__logs__": rows}, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


class Session:
    """Bounded local SQLite queue; all disk and network work stays on a background thread."""
    def __init__(self, path: Path, endpoint: str, poc_id: str, version: str):
        self.path = path
        self.endpoint = endpoint
        self.poc_id = poc_id
        self.is_test = poc_id != PRODUCTION_SCOPE
        self.version = version if re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", version) else "unknown"
        self.queue: queue.Queue[dict[str, str]] = queue.Queue(maxsize=64)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.ready = threading.Event()
        self.writer_done = threading.Event()
        self.writer = threading.Thread(target=self._write_loop, daemon=True, name="arky-telemetry-write")
        self.sender = threading.Thread(target=self._send_loop, daemon=True, name="arky-telemetry-send")
        self.writer.start()
        self.sender.start()

    def offer(self, kind: str, platform: str, **fields: str) -> bool:
        if self.stop.is_set() or kind not in {"app_start", "environment_check", "route_start", "route_end"}:
            return False
        allowed = {"brand", "route_id", "result", "error_category", "detection_id", "detection_purpose",
                   "execution_id", "start_day", "stat_day", "closeout", "pc_client", "server_group"}
        if not fields.keys() <= allowed or any(not isinstance(v, str) or len(v) > 64 for v in fields.values()):
            return False
        if fields.get("route_id", "none") not in ROUTES | {"none"}:
            return False
        if (fields.get("brand", "unknown") not in BRANDS | {"unknown"}
                or fields.get("pc_client", "unknown") not in PC_CLIENTS | {"unknown"}
                or fields.get("server_group", "unknown") not in SERVER_GROUPS | {"unknown"}):
            return False
        if fields.get("result", "none") not in {"none", "pass", "fail", "completed", "normal_end", "resource_limited", "user_stop", "error_safe_stop", "awaiting_confirmation", "interrupted"}:
            return False
        error = fields.get("error_category", "none")
        if error not in {"none", "unknown", "receipt_unclear"} and not ENV_CODE.fullmatch(error):
            return False
        if any(key in fields and not ID_RE.fullmatch(fields[key]) for key in ("detection_id", "execution_id")):
            return False
        if any(key in fields and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields[key]) for key in ("start_day", "stat_day")):
            return False
        if fields.get("detection_purpose", "manual") not in {"manual", "pre_run"} or fields.get("closeout", "unknown") not in {"unknown", "unconfirmed"}:
            return False
        row = {
            "schema": "1", "is_test": "true" if self.is_test else "false", "event_id": _id(),
            "stat_day": _day(), "version": self.version,
            "platform": platform if platform in {"pc", "emulator"} else "unknown",
            "brand": "unknown", "pc_client": "unknown", "server_group": "unknown",
            "event_kind": kind, "route_id": "none",
            "result": "none", "error_category": "none", **fields,
        }
        if self.is_test:
            row["poc_id"] = self.poc_id
        try:
            self.queue.put_nowait(row)
            self.wake.set()
            return True
        except queue.Full:
            return False

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(self.path, timeout=1)
        c.executescript("""
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY,day TEXT NOT NULL,row BLOB NOT NULL);
        """)
        # The test queue is scoped to one trial; installation identity is not.
        # A single SQLite transaction makes concurrent GUI/worker startup agree.
        previous = c.execute("SELECT v FROM meta WHERE k='install_id'").fetchone()
        with closing(sqlite3.connect(self.path.parent / "identity.sqlite", timeout=3)) as identity:
            with identity:
                identity.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT NOT NULL)")
                identity.execute("INSERT OR IGNORE INTO meta VALUES('install_id',?)",
                                 (previous[0] if previous and ID_RE.fullmatch(previous[0]) else _id(),))
                install = identity.execute("SELECT v FROM meta WHERE k='install_id'").fetchone()[0]
        with c:
            c.execute("INSERT OR REPLACE INTO meta VALUES('install_id',?)", (install,))
        return c

    def _store(self, c: sqlite3.Connection) -> None:
        install = c.execute("SELECT v FROM meta WHERE k='install_id'").fetchone()[0]
        while True:
            try:
                row = self.queue.get_nowait()
            except queue.Empty:
                break
            try:
                if _config(self.path.parent.parent) != (self.endpoint, self.poc_id):
                    continue
                row["install_id"] = install
                with c:
                    count = c.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
                    if count < MAX_ROWS or row["event_kind"] == "route_end" and count < MAX_ROWS + 32:
                        c.execute("INSERT INTO pending VALUES(?,?,?)",
                                  (row["event_id"], row["stat_day"], json.dumps(row, separators=(",", ":"))))
            finally:
                self.queue.task_done()

    def _send(self, c: sqlite3.Connection) -> bool:
        # The operator may close or expire a deployment while the app is open.
        # Do not send queued rows for a revoked or replaced profile.
        if _config(self.path.parent.parent) != (self.endpoint, self.poc_id):
            with c:
                c.execute("DELETE FROM pending")
            return True
        expiry = (datetime.now(CN).date() - timedelta(days=29 if self.is_test else 6)).isoformat()
        with c:
            c.execute("DELETE FROM pending WHERE day<?", (expiry,))
        rows: list[dict[str, str]] = []
        ids: list[str] = []
        for eid, row in c.execute("SELECT id,row FROM pending ORDER BY rowid LIMIT ?", (MAX_BATCH,)):
            candidate = rows + [json.loads(row)]
            if len(_encode(candidate)) > MAX_BODY:
                break
            rows = candidate
            ids.append(eid)
        if not rows:
            return True
        if not _post(self.endpoint, _encode(rows)):
            return False
        with c:
            c.executemany("DELETE FROM pending WHERE id=?", [(x,) for x in ids])
        return True

    def _write_loop(self) -> None:
        try:
            c = self._connect()
            self.ready.set()
            try:
                while not self.stop.is_set() or not self.queue.empty():
                    self.wake.clear()
                    self._store(c)
                    self.wake.wait(.1)
                self._store(c)
            finally:
                c.close()
        except Exception:
            return
        finally:
            self.writer_done.set()
            self.ready.set()

    def _send_loop(self) -> None:
        try:
            self.ready.wait()
            c = self._connect()
            try:
                retry = 10
                while not self.stop.is_set():
                    ok = self._send(c)
                    self.stop.wait(1 if ok else retry)
                    retry = 10 if ok else min(300, retry * 2)
                self.writer_done.wait(1)
                self._send(c)
            finally:
                c.close()
        except Exception:
            return

    def close(self) -> None:
        self.stop.set()
        self.wake.set()
        # Give the local journal a short chance to persist the final row. Never wait
        # for the cloud: the daemon sender may finish or the next process can retry.
        self.writer.join(timeout=MAX_CLOSE_WAIT)


def _session(data_root: Path, version: str) -> Session | None:
    global _SESSION
    config = _config(data_root)
    if config is None:
        return None
    try:
        with _SESSION_LOCK:
            if _SESSION is None:
                endpoint, poc_id = config
                folder = "telemetry" if poc_id == PRODUCTION_SCOPE else "telemetry-test"
                _SESSION = Session(data_root / folder / (poc_id + ".sqlite"), endpoint, poc_id, version)
            return _SESSION
    except Exception:
        return None


@_best_effort
def close() -> None:
    global _SESSION
    s = _SESSION
    _SESSION = None
    if s is not None:
        s.close()


@_best_effort
def app_started(data_root: Path, version: str) -> None:
    s = _session(data_root, version)
    if s is not None:
        s.offer("app_start", "unknown")


@_best_effort
def environment_result(data_root: Path, version: str, backend: str, *, passed: bool,
                       error_code: str | None, brand: str, recheck: bool,
                       pc_client: str = "", server_group: str = "") -> None:
    s = _session(data_root, version)
    if s is not None:
        s.offer("environment_check", backend, result="pass" if passed else "fail",
                error_category="none" if passed else error_code if error_code and ENV_CODE.fullmatch(error_code) else "ENV-UNKNOWN",
                detection_id=_id(), detection_purpose="pre_run" if recheck else "manual",
                **_dimensions(backend, {"brand": brand, "pc_client": pc_client, "server_group": server_group}))


class RouteTelemetry:
    def __init__(self, session: Session, backend: str, dimensions: dict[str, str] | None = None):
        self.session = session
        self.backend = backend
        self.dimensions = _dimensions(backend, dimensions or {})
        self.active: dict[str, tuple[str, str]] = {}

    @_best_effort
    def start(self, route: str) -> None:
        if route not in ROUTES:
            return
        eid, day = _id(), _day()
        if self.session.offer("route_start", self.backend, route_id=route, execution_id=eid, start_day=day,
                              **self.dimensions):
            self.active[route] = (eid, day)

    @_best_effort
    def finish(self, outcome: Any) -> None:
        key = self.active.pop(outcome.mode, None)
        if key is None:
            return
        status = outcome.status
        result = {
            "completed": "normal_end" if outcome.natural_end else "completed",
            "resource": "normal_end" if outcome.natural_end or outcome.reached_target() else "resource_limited",
            "stopped": "user_stop", "failed": "error_safe_stop",
            "awaiting_confirmation": "awaiting_confirmation",
        }.get(status, "interrupted")
        error = {"error_safe_stop": "unknown", "awaiting_confirmation": "receipt_unclear", "interrupted": "unknown"}.get(result, "none")
        self.session.offer("route_end", self.backend, route_id=outcome.mode, execution_id=key[0], start_day=key[1],
                           stat_day=key[1], result=result, error_category=error,
                           closeout="unconfirmed" if outcome.closeout_warning else "unknown",
                           **self.dimensions)

@_best_effort
def route_session(data_root: Path, version: str, backend: str, live: bool) -> RouteTelemetry | None:
    s = _session(data_root, version) if live else None
    if s is None:
        return None
    try:
        context = json.loads(os.environ.get(CONTEXT_ENV, "{}"))
        if not isinstance(context, dict) or any(not isinstance(v, str) for v in context.values()):
            context = {}
    except (TypeError, ValueError):
        context = {}
    return RouteTelemetry(s, backend, context)
