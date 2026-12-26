"""Maintainer-only real entry and test transport regressions (no game or external network)."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from auto_game_unified.core import telemetry_poc as t

TEST_ENV = {
    "ARKY_TELEMETRY_TEST": "1",
    "ARKY_TELEMETRY_TEST_ENDPOINT": "https://arky-poc-test-only.cn-hangzhou.log.aliyuncs.com/logstores/telemetry-poc/track",
    "ARKY_TELEMETRY_TEST_ID": "a" * 32,
}


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.rows: list[dict[str, str]] = []

    def tearDown(self):
        t.close()
        self.temp.cleanup()

    def receive(self, _endpoint, body):
        self.rows.extend(json.loads(body)["__logs__"])
        return True

    def test_off_and_invalid_config_do_not_create_storage_or_request(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(t, "_post", self.receive):
            t.app_started(self.root, "0.1.7")
            self.assertIsNone(t.route_session(self.root, "0.1.7", "pc", True))
            t.environment_result(self.root, "0.1.7", "pc", passed=True,
                                 error_code=None, brand="", recheck=False)
        with patch.dict(os.environ, TEST_ENV | {"ARKY_TELEMETRY_TEST_ENDPOINT": "https://example.invalid"}):
            self.assertIsNone(t.route_session(self.root, "0.1.7", "pc", True))
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.rows, [])

    def test_app_environment_events_and_local_queue_retry(self):
        with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", return_value=False):
            t.app_started(self.root, "0.1.7")
            t.environment_result(self.root, "0.1.7", "emulator", passed=False,
                                 error_code="ENV-ADB-003", brand="ldplayer", recheck=True)
            t.close()
        db = self.root / "telemetry-test" / ("a" * 32 + ".sqlite")
        with sqlite3.connect(db) as c:
            pending = [json.loads(row) for (row,) in c.execute("SELECT row FROM pending")]
        self.assertEqual(len(pending), 2)
        with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", self.receive):
            t.app_started(self.root, "0.1.7")
            t.close()
        recovered = {r["event_id"] for r in self.rows}
        self.assertTrue({r["event_id"] for r in pending} <= recovered)
        self.assertEqual(len({r["install_id"] for r in self.rows}), 1)
        self.assertIn("ENV-ADB-003", {r["error_category"] for r in self.rows})

    def test_lost_ack_reuses_event_ids_for_sls_query_dedup(self):
        def commit_but_lose_ack(endpoint, body):
            self.receive(endpoint, body)
            return False
        with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", commit_but_lose_ack):
            t.app_started(self.root, "0.1.7")
            t.close()
        before = {r["event_id"] for r in self.rows}
        self.assertEqual(len(before), 1)
        with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", self.receive):
            s = t._session(self.root, "0.1.7")
            assert s is not None
            t.close()
        self.assertGreaterEqual(len(self.rows), 2)
        self.assertEqual({r["event_id"] for r in self.rows}, before)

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
        with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", self.receive):
            s = t._session(self.root, "0.1.7")
            assert s is not None
            self.assertFalse(s.offer("app_start", "pc", account="private"))
            self.assertFalse(s.offer("route_start", "pc", route_id="arbitrary string"))
            self.assertFalse(s.offer("environment_check", "pc", error_category="secret raw exception"))
            self.assertTrue(s.offer("app_start", "pc"))
            t.close()
        self.assertEqual(len({r["event_id"] for r in self.rows}), 1)
        self.assertNotIn("account", self.rows[0])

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
                with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", self.receive), \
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
        with patch.dict(os.environ, TEST_ENV), patch.object(t, "_post", self.receive), \
             patch.object(main, "DATA_ROOT", self.root), patch.object(main, "run_mode", return_value=main.RunResult(1)):
            main.main(["--mode", "shop_refresh", "--window-backend", "emulator"])
        self.assertEqual(self.rows, [])
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
