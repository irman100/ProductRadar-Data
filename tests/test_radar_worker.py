"""Offline Windows-worker contract testing (temporary files, loopback only)."""
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from ops import radar_worker as rw
from tests.test_sourcing_economics import fixture

REPO = Path(__file__).resolve().parents[1]
JOB = dict(id="1" * 32, kind="import_observations", lease="2" * 64)
TOKEN = "a" * 64
SOURCE = next((REPO / "data/research/observations").glob("2026-12-19-wildberries-*.json"))


@contextmanager
def local_broker(claim_document, *, redirect=False):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            calls.append((self.path, json.loads(data), self.headers.get("Authorization")))
            if self.path.endswith("/worker/claim") and redirect:
                self.send_response(307)
                self.send_header("Location", "/different-origin-standin")
                self.end_headers()
                return
            if self.path.endswith("/worker/claim"):
                content = claim_document if isinstance(claim_document, bytes) else json.dumps(claim_document).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return
            self.send_response(204)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls
        finally:
            server.shutdown()
            thread.join()


class RadarWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for directory in ["Tools", "Inbox/Observations", "Inbox/Profit", "History", "Reports", "Data", "Secrets"]:
            (self.root / directory).mkdir(parents=True)
        for script in ("radar.py", "sourcing_economics.py"):
            shutil.copyfile(REPO / "scripts" / script, self.root / "Tools" / script)
        (self.root / "Secrets" / "worker-token.txt").write_text(TOKEN + "\n", encoding="ascii")
        self.worker = rw.Worker(self.root)

    def test_api_origin_validation_and_test_loopback(self):
        self.assertEqual(rw.api_base("https://example.com"), "https://example.com/radar-admin/api")
        self.assertEqual(rw.api_base("http://[::1]:8765", True), "http://[::1]:8765/radar-admin/api")
        for raw in (
            "file:///tmp/worker", "http://example.com", "http://localhost.evil.test",
            "https://agent:token@example.com", "https://example.com/?token=x", "https://example.com/path",
            "https://example.com/#fragment", "https://example.com:0", "https://example.com\t",
        ):
            with self.assertRaises(rw.ProtocolError, msg=raw):
                rw.api_base(raw, True)
        with self.assertRaises(rw.ProtocolError):
            rw.api_base("http://127.0.0.1:8765")

    def test_real_import_and_repeat_are_immutable(self):
        shutil.copyfile(SOURCE, self.root / "Inbox/Observations/wb.json")
        with local_broker({"job": JOB}) as (origin, calls):
            client = rw.Client(origin, TOKEN, True)
            self.assertEqual(rw.run_once(client, self.worker), "succeeded")
            files = list((self.root / "History").glob("*.json"))
            self.assertEqual(len(files), 1)
            first = files[0].read_bytes()
            self.assertEqual(len(json.loads(first)["observations"]), 20)
            self.assertEqual(rw.run_once(client, self.worker), "succeeded")
            self.assertEqual(files[0].read_bytes(), first)
        expected = [("/radar-admin/api/worker/claim", {}, "Bearer " + TOKEN),
                    ("/radar-admin/api/worker/finish", dict(id=JOB["id"], lease=JOB["lease"],
                     status="succeeded", code="ok"), "Bearer " + TOKEN)]
        self.assertEqual(calls, expected + expected)

    def test_real_profit_batch_writes_local_report_only(self):
        (self.root / "Inbox/Profit/profit_batch.json").write_text(
            json.dumps({"budget_rub": 2000, "scenarios": [fixture()]}), encoding="utf-8"
        )
        with local_broker({"job": dict(JOB, kind="profit_batch")}) as (origin, calls):
            self.assertEqual(rw.run_once(rw.Client(origin, TOKEN, True), self.worker), "succeeded")
        report, = (self.root / "Reports").glob("profit-*.json")
        payload = json.loads(report.read_bytes())
        self.assertEqual(payload["screening"][0]["metrics"]["full_lot_profit_rub"], "2100.00")
        self.assertEqual(set(calls[-1][1]), {"id","lease","status","code"})
        self.assertNotIn("profit", json.dumps(calls[-1][1]))

    def test_malformed_snapshot_prevents_import(self):
        inbox = self.root / "Inbox/Observations"
        shutil.copyfile(SOURCE, inbox / "a-valid.json")
        (inbox / "z-malformed.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.worker.execute("import_observations"), ("failed", "invalid_input"))
        self.assertEqual(list((self.root / "History").iterdir()), [])

    def test_local_reparse_and_symbolic_paths_disallowed(self):
        link = self.root / "Inbox/Observations/linked.json"
        try:
            link.symlink_to(SOURCE)
        except OSError:
            self.skipTest("local account cannot create test symlinks")
        with patch.object(self.worker, "invoke") as invoke:
            self.assertEqual(self.worker.execute("import_observations"), ("failed", "invalid_input"))
            invoke.assert_not_called()

    def test_unknown_kind_cannot_execute(self):
        with patch.object(self.worker, "invoke") as invoke:
            with local_broker({"job": dict(JOB, kind="powershell -Command whoami")}) as (origin, calls):
                out = rw.run_once(rw.Client(origin, TOKEN, True), self.worker)
            self.assertEqual(out, "failed")
            self.assertEqual(calls[-1][1]["code"], "invalid_input")
            invoke.assert_not_called()

    def test_bad_lease_extra_parameters_and_duplicate_json_do_not_write(self):
        for bad in (
            {"job": dict(JOB, lease="not-a-lease")},
            {"job": dict(JOB, id="../untrusted")},
            {"job": dict(JOB, path="C:/unapproved")},
            b'{"job":null,"job":null}',
            b"x" * (rw.MAX_PROTOCOL + 1),
        ):
            with self.subTest(bad=str(bad)[:100]), local_broker(bad) as (origin, calls):
                with patch.object(self.worker, "execute") as execute:
                    with self.assertRaises(rw.ProtocolError):
                        rw.run_once(rw.Client(origin, TOKEN, True), self.worker)
                    execute.assert_not_called()
                self.assertEqual(len(calls), 1)

    def test_redirect_is_never_followed(self):
        with local_broker({"job": JOB}, redirect=True) as (origin, calls):
            with self.assertRaises(HTTPError) as err:
                rw.Client(origin, TOKEN, True).claim()
        self.assertEqual(err.exception.code, 307)
        self.assertEqual(len(calls), 1)

    def test_attended_has_no_default_browser_or_local_write(self):
        with patch.object(rw.os, "startfile", create=True) as open_file:
            with local_broker({"job": dict(JOB, kind="collect_wb_attended")}) as (origin, calls):
                self.assertEqual(rw.run_once(rw.Client(origin, TOKEN, True), self.worker), "needs_operator")
            open_file.assert_not_called()
        self.assertEqual(calls[-1][1]["code"], "browser_required")
        self.assertEqual(list((self.root / "History").iterdir()), [])

    def test_cli_token_file_not_echoed_and_empty_is_ok(self):
        output = io.StringIO()
        with local_broker({"job": None}) as (origin, calls), redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(rw.main(["--test-http", "--root", str(self.root), "--base-url", origin]), 0)
        self.assertEqual(len(calls), 1)
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertNotIn(str(self.root), output.getvalue())
        self.assertIn("empty", output.getvalue())


if __name__ == "__main__":
    unittest.main()
