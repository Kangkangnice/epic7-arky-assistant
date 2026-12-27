"""Maintainer-only real entry and test transport regressions (no game or external network)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from auto_game_unified.core import telemetry_poc as t

TEST_ENDPOINT = "https://arky-poc-test-only.cn-hangzhou.log.aliyuncs.com/logstores/telemetry-poc/track"


@contextmanager
def deployment(root, *, endpoint=TEST_ENDPOINT, trial="a" * 32, enabled=True, expires=None):
    profile = root / "telemetry-test" / "deployment.json"
    profile.parent.mkdir(parents=True, exist_ok=True)
    previous = profile.read_bytes() if profile.exists() else None
    # No developer startup variables. A normal installation reads the provisioned profile.
    payload = {"schema": 1, "endpoint": endpoint, "deployment_id": trial,
               "expires_at": (expires or datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
    if not enabled:
        payload["enabled"] = False
    profile.write_text(json.dumps(payload), encoding="utf-8")
    try:
        yield
    finally:
        if previous is None:
            profile.unlink(missing_ok=True)
        else:
            profile.write_bytes(previous)



# Tests that assert asynchronously delivered data must wait for the background
# worker explicitly, rather than imposing network waits on production close().
_ORIGINAL_CLOSE = t.close


def close_and_join():
    session = t._SESSION
    _ORIGINAL_CLOSE()
    if session is not None:
        session.writer.join(timeout=5)
        session.sender.join(timeout=8)
        assert not session.writer.is_alive() and not session.sender.is_alive()


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.rows: list[dict[str, str]] = []

    def tearDown(self):
        close_and_join()
        self.temp.cleanup()

    def receive(self, _endpoint, body):
        self.rows.extend(json.loads(body)["__logs__"])
        return True

    def test_private_queue_files_are_ignored_by_git(self):
        repo = Path(__file__).resolve().parents[1]
        artifacts = [
            "telemetry-test/proof.sqlite", "telemetry-test/proof.sqlite-wal",
            "telemetry-test/proof.sqlite-shm", "telemetry-test/proof.sqlite-journal",
            "telemetry/production.sqlite", "telemetry/identity.sqlite",
        ]
        checked = subprocess.run(["git", "check-ignore", "--no-index", *artifacts],
                                 cwd=repo, capture_output=True, text=True, encoding="utf-8",
                                 check=True, timeout=10)
        self.assertEqual(set(checked.stdout.splitlines()), set(artifacts))
        tracked = subprocess.run(["git", "check-ignore", "--no-index", "core/telemetry_poc.py"],
                                 cwd=repo, capture_output=True, check=False, timeout=10)
        self.assertEqual(tracked.returncode, 1)

    def test_off_and_invalid_config_do_not_create_storage_or_request(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(t, "_post", self.receive):
            t.app_started(self.root, "0.1.7")
            self.assertIsNone(t.route_session(self.root, "0.1.7", "pc", True))
            t.environment_result(self.root, "0.1.7", "pc", passed=True,
                                 error_code=None, brand="", recheck=False)
        with deployment(self.root, endpoint="https://example.invalid"):
            self.assertIsNone(t.route_session(self.root, "0.1.7", "pc", True))
        self.assertEqual(list(self.root.rglob("*.sqlite")), [])
        self.assertEqual(self.rows, [])

    def test_ordinary_start_defaults_on_and_expired_deployment_stays_off(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(t, "_post", self.receive):
            for kwargs in ({"enabled": False}, {"expires": datetime.now(timezone.utc) - timedelta(seconds=1)}):
                with deployment(self.root, **kwargs):
                    t.app_started(self.root, "0.1.7")
                    self.assertIsNone(t.route_session(self.root, "0.1.7", "pc", True))
            self.assertEqual(self.rows, [])
            with deployment(self.root):
                t.app_started(self.root, "0.1.7")
                close_and_join()
        self.assertEqual([row["event_kind"] for row in self.rows], ["app_start"])

    def test_failures_are_invisible_at_all_business_entrypoints(self):
        from types import SimpleNamespace
        with deployment(self.root), patch.object(t, "_config", side_effect=OSError("disk")):
            t.app_started(self.root, "0.1.7")
            t.environment_result(self.root, "0.1.7", "pc", passed=True,
                                 error_code=None, brand="", recheck=False)
            self.assertEqual(t.request_context("pc", SimpleNamespace(), root=self.root), {})
            self.assertIsNone(t.route_session(self.root, "0.1.7", "pc", True))
        with deployment(self.root), patch.object(t, "_post", self.receive):
            with patch.object(t.Session, "offer", side_effect=RuntimeError("queue")):
                t.app_started(self.root, "0.1.7")
                t.environment_result(self.root, "0.1.7", "pc", passed=True,
                                     error_code=None, brand="", recheck=False)
                route = t.route_session(self.root, "0.1.7", "pc", True)
                self.assertIsNotNone(route)
                route.start("shop_refresh")
                route.finish(SimpleNamespace(mode="shop_refresh"))
            close_and_join()

    def test_cloud_failure_never_delays_exit(self):
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def slow_post(endpoint, body):
            entered.set()
            release.wait(5)
            finished.set()
            return False

        with deployment(self.root), patch.object(t, "_post", slow_post):
            t.app_started(self.root, "0.1.7")
            self.assertTrue(entered.wait(3))
            session = t._SESSION
            assert session is not None
            started = time.monotonic()
            try:
                t.close()
                self.assertLess(time.monotonic() - started, 0.75)
            finally:
                release.set()
                self.assertTrue(finished.wait(3))
                session.sender.join(timeout=3)
                self.assertFalse(session.sender.is_alive())

    def test_app_environment_events_and_local_queue_retry(self):
        with deployment(self.root), patch.object(t, "_post", return_value=False):
            t.app_started(self.root, "0.1.7")
            t.environment_result(self.root, "0.1.7", "emulator", passed=False,
                                 error_code="ENV-ADB-003", brand="ldplayer", recheck=True)
            close_and_join()
        db = self.root / "telemetry-test" / ("a" * 32 + ".sqlite")
        with closing(sqlite3.connect(db)) as c:
            pending = [json.loads(row) for (row,) in c.execute("SELECT row FROM pending")]
        self.assertEqual(len(pending), 2)
        with deployment(self.root), patch.object(t, "_post", self.receive):
            t.app_started(self.root, "0.1.7")
            close_and_join()
        recovered = {r["event_id"] for r in self.rows}
        self.assertTrue({r["event_id"] for r in pending} <= recovered)
        self.assertEqual(len({r["install_id"] for r in self.rows}), 1)
        self.assertIn("ENV-ADB-003", {r["error_category"] for r in self.rows})

    def test_distinct_installations_stable_across_restart_and_trial(self):
        from types import SimpleNamespace
        outcome = SimpleNamespace(mode="shop_refresh", status="completed",
                                  natural_end=False, closeout_warning=None, reached_target=lambda: True)
        for root, trial in [(self.root / "A", "a"), (self.root / "A", "b"),
                            (self.root / "B", "a")]:
            with deployment(root, trial=trial * 32), \
                 patch.object(t, "_post", self.receive):
                telemetry = t.route_session(root, "0.1.7", "emulator", True)
                assert telemetry is not None
                telemetry.start("shop_refresh")
                telemetry.finish(outcome)
                close_and_join()
        unique = {row["event_id"]: row for row in self.rows}
        starts = [row for row in unique.values() if row["event_kind"] == "route_start"]
        ends = [row for row in unique.values() if row["event_kind"] == "route_end"]
        self.assertEqual(len(starts), 3)
        self.assertEqual(len(ends), 3)
        self.assertEqual(len({row["install_id"] for row in starts}), 2)
        self.assertEqual(len({row["execution_id"] for row in starts}), 3)
        self.assertEqual({row["execution_id"] for row in starts},
                         {row["execution_id"] for row in ends})
        self.assertEqual(len({row["install_id"] for row in starts
                              if row["poc_id"] == "b" * 32}
                             & {row["install_id"] for row in starts
                                if row["poc_id"] == "a" * 32}), 1)

    def test_preflight_dimensions_flow_to_route_without_private_fields(self):
        from types import SimpleNamespace
        report = SimpleNamespace(brand="mumu", pc_client="steam", emulator_region="overseas",
                                 emulator_package="private-package", adb_connection="private")
        with deployment(self.root):
            context = t.request_context("emulator", report, root=self.root)
            self.assertEqual(context, {"brand": "mumu", "pc_client": "unknown",
                                       "server_group": "overseas"})
        with deployment(self.root), patch.dict(os.environ, {t.CONTEXT_ENV: json.dumps(context | {"account": "private"})}), \
             patch.object(t, "_post", self.receive):
            t.environment_result(self.root, "0.1.7", "emulator", passed=True,
                                 error_code=None, brand="mumu", recheck=False, server_group="overseas")
            x = t.route_session(self.root, "0.1.7", "emulator", True)
            assert x is not None
            x.start("shop_refresh")
            x.finish(SimpleNamespace(mode="shop_refresh", status="completed", natural_end=False,
                                     closeout_warning=None, reached_target=lambda: True))
            close_and_join()
        self.assertEqual(len(self.rows), 3)
        self.assertTrue(all(row["brand"] == "mumu" and row["server_group"] == "overseas"
                            for row in self.rows))
        self.assertNotIn("private", json.dumps(self.rows))

    def test_lost_ack_reuses_event_ids_for_sls_query_dedup(self):
        def commit_but_lose_ack(endpoint, body):
            self.receive(endpoint, body)
            return False
        with deployment(self.root), patch.object(t, "_post", commit_but_lose_ack):
            t.app_started(self.root, "0.1.7")
            close_and_join()
        before = {r["event_id"] for r in self.rows}
        self.assertEqual(len(before), 1)
        with deployment(self.root), patch.object(t, "_post", self.receive):
            s = t._session(self.root, "0.1.7")
            assert s is not None
            close_and_join()
        self.assertGreaterEqual(len(self.rows), 2)
        self.assertEqual({r["event_id"] for r in self.rows}, before)

    def test_gui_worker_share_installation_and_recover_across_processes(self):
        env = os.environ.copy() | {"TEST_ROOT": str(self.root)}
        parent = str(Path(__file__).resolve().parents[2])
        preamble = (
            "from auto_game_unified.core import telemetry_poc as t;"
            "from auto_game_unified.tests.test_telemetry_poc import close_and_join;"
            "from pathlib import Path;import os;"
            "p=Path(os.environ['TEST_ROOT']);"
            "t._post=lambda *args:False;"
        )
        gui = (
            preamble + "t.app_started(p,'0.1.7');"
            "t.environment_result(p,'0.1.7','emulator',passed=True,"
            "error_code=None,brand='mumu',recheck=False);close_and_join()"
        )
        worker = (
            preamble + "from types import SimpleNamespace;"
            "x=t.route_session(p,'0.1.7','emulator',True);x.start('shop_refresh');"
            "x.finish(SimpleNamespace(mode='shop_refresh',status='completed',"
            "natural_end=False,closeout_warning=None,reached_target=lambda:True));close_and_join()"
        )
        with deployment(self.root), \
             subprocess.Popen([sys.executable, "-c", gui], cwd=parent, env=env) as a, \
             subprocess.Popen([sys.executable, "-c", worker], cwd=parent, env=env) as b:
            self.assertEqual(a.wait(timeout=15), 0)
            self.assertEqual(b.wait(timeout=15), 0)
        db = self.root / "telemetry-test" / ("a" * 32 + ".sqlite")
        with closing(sqlite3.connect(db)) as c:
            pending = [json.loads(row) for (row,) in c.execute("SELECT row FROM pending")]
        self.assertEqual(len(pending), 4)
        self.assertEqual(len({row["install_id"] for row in pending}), 1)
        self.assertEqual({row["event_kind"] for row in pending},
                         {"app_start", "environment_check", "route_start", "route_end"})
        recover = (
            preamble + "t._post=lambda ep,body:(print(body.decode(),flush=True) or True);"
            "t._session(p,'0.1.7');close_and_join()"
        )
        with deployment(self.root):
            received = subprocess.run([sys.executable, "-c", recover], cwd=parent, env=env,
                                      capture_output=True, text=True, encoding="utf-8",
                                      timeout=15, check=True)
        rows = [row for line in received.stdout.splitlines()
                for row in json.loads(line)["__logs__"]]
        self.assertEqual({row["event_id"] for row in rows},
                         {row["event_id"] for row in pending})
        with closing(sqlite3.connect(db)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM pending").fetchone()[0], 0)

    def test_sls_http_shape_and_reject_redirect(self):
        seen = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                seen.append((self.path, self.headers["x-log-apiversion"], self.headers["x-log-bodyrawsize"], body))
                self.send_response(302 if self.path == "/redirect" else 200)
                if self.path == "/redirect":
                    self.send_header("Location", "/unexpected")
                self.end_headers()
            def log_message(self, *_args):
                pass
        httpd = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{httpd.server_port}"
        body = t._encode([{"event_id": "a" * 32}])
        try:
            self.assertTrue(t._post(url + "/logstores/telemetry-poc/track", body))
            self.assertFalse(t._post(url + "/redirect", body))
            self.assertEqual(seen[0], ("/logstores/telemetry-poc/track", "0.6.0", str(len(body)), body))
            self.assertEqual(len(seen), 2)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join()

    def test_private_free_text_is_rejected(self):
        with deployment(self.root), patch.object(t, "_post", self.receive):
            s = t._session(self.root, "0.1.7")
            assert s is not None
            self.assertFalse(s.offer("app_start", "pc", account="private"))
            self.assertFalse(s.offer("route_start", "pc", route_id="arbitrary string"))
            self.assertFalse(s.offer("environment_check", "pc", error_category="secret raw exception"))
            self.assertTrue(s.offer("app_start", "pc"))
            close_and_join()
        self.assertEqual(len({r["event_id"] for r in self.rows}), 1)
        self.assertNotIn("account", self.rows[0])

    def test_production_release_requires_notice_and_never_sends_ci(self):
        from auto_game_unified.desktop.onboarding import record_consent
        with patch.dict(os.environ, {}, clear=True), patch.object(t.sys, "frozen", True, create=True):
            self.assertIsNone(t._config(self.root))
            self.assertTrue(record_consent(self.root))
            self.assertEqual(t._config(self.root), (t.PRODUCTION_ENDPOINT, t.PRODUCTION_SCOPE))
            with patch.dict(os.environ, {"CI": "true"}):
                self.assertIsNone(t._config(self.root))
            with patch.object(t.sys, "frozen", False):
                self.assertIsNone(t._config(self.root))

    def test_production_real_events_keep_separate_identity_and_ids(self):
        from auto_game_unified.desktop.onboarding import record_consent
        from types import SimpleNamespace
        self.assertTrue(record_consent(self.root))
        with patch.dict(os.environ, {}, clear=True), patch.object(t.sys, "frozen", True, create=True), \
             patch.object(t, "_post", self.receive):
            t.app_started(self.root, "0.1.8")
            t.environment_result(self.root, "0.1.8", "pc", passed=True, error_code=None,
                                 brand="", recheck=False, pc_client="stove")
            close_and_join()
            route = t.route_session(self.root, "0.1.8", "pc", True)
            assert route is not None
            route.start("shop_refresh")
            route.finish(SimpleNamespace(mode="shop_refresh", status="completed",
                         natural_end=False, closeout_warning=None, reached_target=lambda: True))
            close_and_join()
            with deployment(self.root, endpoint=t.PRODUCTION_ENDPOINT):
                t.app_started(self.root, "0.1.8")
                close_and_join()
        unique = {r["event_id"]: r for r in self.rows}.values()
        production = [r for r in unique if r["is_test"] == "false"]
        trial = [r for r in unique if r["is_test"] == "true"]
        self.assertEqual(len(production), 4)
        self.assertEqual(len(trial), 1)
        self.assertTrue(all("poc_id" not in r for r in production))
        self.assertEqual(len({r["install_id"] for r in production}), 1)
        self.assertNotEqual(production[0]["install_id"], trial[0]["install_id"])
        starts = [r for r in production if r["event_kind"] == "route_start"]
        ends = [r for r in production if r["event_kind"] == "route_end"]
        self.assertEqual(starts[0]["execution_id"], ends[0]["execution_id"])
        self.assertEqual(ends[0]["result"], "completed")
        self.assertTrue((self.root / "telemetry" / "production.sqlite").exists())

    def test_user_entry_daily_real_orchestrator_and_terminal(self):
        from auto_game_unified import main
        from auto_game_unified.core.runtime import ManualStop
        for result, expected, exit_code in [
            (main.RunResult(1), "completed", 0),
            (RuntimeError("private account text"), "error_safe_stop", 1),
            (ManualStop("private stop text"), "user_stop", 130),
            (main.RunResult(0, resource_exhausted=True), "resource_limited", 0),
        ]:
            with self.subTest(expected=expected):
                self.rows.clear()
                def run_mode(result=result, **_kwargs):
                    if isinstance(result, Exception):
                        raise result
                    return result
                with deployment(self.root), patch.object(t, "_post", self.receive), \
                     patch.object(t, "close", close_and_join), \
                     patch.object(main, "DATA_ROOT", self.root), patch.object(main, "run_mode", run_mode), \
                     patch.object(main, "_notify_daily"), patch.object(main, "_build_daily_probe_reading_account", return_value=None):
                    rc = main.main(["--daily", "--daily-tasks", "shop_refresh:1", "--live", "--confirm", "RUN",
                                    "--window-backend", "emulator", "--countdown-reminder", "off"])
                unique = {r["event_id"]: r for r in self.rows}
                starts = [r for r in unique.values() if r["event_kind"] == "route_start"]
                ends = [r for r in unique.values() if r["event_kind"] == "route_end"]
                self.assertEqual(rc, exit_code)
                self.assertEqual(len(starts), 1)
                self.assertEqual(len(ends), 1)
                self.assertEqual(starts[0]["execution_id"], ends[0]["execution_id"])
                self.assertEqual(ends[0]["result"], expected)
                self.assertNotIn("private", json.dumps(list(unique.values())))

    def test_user_entry_single_dry_run_never_reports(self):
        from auto_game_unified import main
        with deployment(self.root), patch.object(t, "_post", self.receive), \
             patch.object(main, "DATA_ROOT", self.root), patch.object(main, "run_mode", return_value=main.RunResult(1)):
            main.main(["--mode", "shop_refresh", "--window-backend", "emulator"])
        self.assertEqual(self.rows, [])
        self.assertEqual(list(self.root.rglob("*.sqlite")), [])


if __name__ == "__main__":
    unittest.main()
