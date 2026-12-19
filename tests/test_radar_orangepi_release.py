from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

if sys.platform != "linux":
    raise unittest.SkipTest("Orange Pi release transactions are tested on Linux only")

from scripts import radar_orangepi_release as release


ROOT = Path(__file__).resolve().parents[1]
OLD = b"<!doctype html><html><body>old-index</body></html>"
ARCHIVE = b"<!doctype html><html><body>existing-archive</body></html>"


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.public = self.root / "public"
        self.public.mkdir()
        self.index = self.public / "index.html"
        self.index.write_bytes(OLD)
        self.index.chmod(0o640)
        self.archive = self.public / "catalog-archive.html"
        self.archive.write_bytes(ARCHIVE)
        self.backup = self.root / "backup"
        self.stage = self.root / "stage"
        self.staged = release.stage_release(ROOT, self.commit, "procurement", self.stage)
        self.expected = self.staged["index_sha256"]

    def apply(self, mode="atomic", **extra):
        return release.install_release(self.stage, self.expected, self.public, self.index, self.backup, mode, **extra)

    def rollback(self, mode="atomic", **extra):
        return release.restore_release(self.public, self.index, self.backup, mode, **extra)

    def test_exact_commit_main_and_procurement_are_distinct_reproducible_packages(self):
        for page in ("procurement", "main"):
            dst = self.root / ("second-" + page)
            m = release.stage_release(ROOT, self.commit, page, dst)
            payload, meta = release.verify_stage(dst, m["index_sha256"])
            self.assertEqual(self.commit, meta["commit"])
            self.assertIn(b'id="radar-embedded-data"', payload)
            self.assertIn(b'id="radar-research"', payload)
            self.assertNotIn(b'serviceWorker.register', payload)
            self.assertNotIn(b'link rel="manifest"', payload)
            self.assertNotIn(b'src="./assets/', payload)
            self.assertNotIn(b'src="../../docs/assets/', payload)
            self.assertEqual(sorted(x.name for x in dst.iterdir()), ["index.html", "release.json"])
            if page == "procurement":
                self.assertEqual(self.expected, m["index_sha256"])
                self.assertIn(b'radar-procurement-v1', payload)
                self.assertIn(b'./catalog-archive.html', payload)
            else:
                self.assertNotEqual(self.expected, m["index_sha256"])
        with self.assertRaisesRegex(ValueError, "complete lowercase"):
            release.stage_release(ROOT, "main", "main", self.root / "bad")

    def test_dry_runs_do_not_overwrite_or_back_up(self):
        self.assertEqual(self.apply()["status"], "dry_run_no_changes")
        self.assertEqual(self.index.read_bytes(), OLD)
        self.assertFalse(self.backup.exists())

    def test_atomic_install_private_backup_and_rollback(self):
        old_inode = self.index.stat().st_ino
        report = self.apply(write=True)
        self.assertEqual(report["status"], "installed_verified")
        self.assertNotEqual(self.index.stat().st_ino, old_inode)
        self.assertEqual(self.index.stat().st_mode & 0o777, 0o640)
        self.assertEqual(release.sha(self.index.read_bytes()), self.expected)
        self.assertEqual((self.backup / release.BACKUP_HTML).read_bytes(), OLD)
        self.assertEqual(self.backup.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.archive.read_bytes(), ARCHIVE)
        self.assertEqual(self.rollback()["status"], "dry_run_no_changes")
        self.assertEqual(release.sha(self.index.read_bytes()), self.expected)
        self.assertEqual(self.rollback(write=True)["status"], "rolled_back_verified")
        self.assertEqual(self.index.read_bytes(), OLD)
        self.assertEqual(self.rollback(write=True)["status"], "already_restored")
        self.assertEqual(self.archive.read_bytes(), ARCHIVE)
        with self.assertRaises(FileExistsError):
            self.apply(write=True)

    def test_single_file_bind_simulation_preserves_inode(self):
        key = self.index.stat().st_ino
        with self.index.open("rb") as held_open:
            self.apply("inplace", write=True)
            self.assertEqual(self.index.stat().st_ino, key)
            self.assertEqual(release.sha(held_open.read()), self.expected)
            self.rollback("inplace", write=True)
            self.assertEqual(self.index.stat().st_ino, key)
            held_open.seek(0)
            self.assertEqual(held_open.read(), OLD)

    def test_partial_write_failure_automatic_restoration_inplace(self):
        real_write = release.write_all
        once = False
        key = self.index.stat().st_ino

        def simulated(fd, data):
            nonlocal once
            if release.sha(data) == self.expected and not once:
                once = True
                os.write(fd, data[:7])
                raise OSError("fake disk write failure")
            return real_write(fd, data)

        with patch.object(release, "write_all", side_effect=simulated):
            with self.assertRaisesRegex(RuntimeError, "previous index restored and verified"):
                self.apply("inplace", write=True)
        self.assertTrue(once)
        self.assertEqual(self.index.read_bytes(), OLD)
        self.assertEqual(self.index.stat().st_ino, key)
        self.assertEqual((self.backup / release.BACKUP_HTML).read_bytes(), OLD)

    def test_stage_hash_backup_hash_unexpected_target_symlink_and_public_backup(self):
        with self.assertRaisesRegex(ValueError, "independently trusted"):
            release.verify_stage(self.stage, "0" * 64)
        with self.assertRaisesRegex(ValueError, "backup must be outside"):
            release.install_release(self.stage, self.expected, self.public, self.index, self.public / "backup", "atomic", write=True)
        with self.assertRaisesRegex(ValueError, "symbolic link refused"):
            link = self.root / "link"
            link.symlink_to(self.public, target_is_directory=True)
            release.install_release(self.stage, self.expected, link, link / "index.html", self.backup, "atomic", write=True)
        self.assertFalse(self.backup.exists())
        baseline = (self.stage / "index.html").read_bytes()
        (self.stage / "index.html").write_bytes(baseline + b"\n")
        with self.assertRaisesRegex(ValueError, "differs from release manifest"):
            self.apply(write=True)
        (self.stage / "index.html").write_bytes(baseline)
        self.apply(write=True)
        backed_up = (self.backup / release.BACKUP_HTML).read_bytes()
        (self.backup / release.BACKUP_HTML).write_bytes(bad := b"bad")
        with self.assertRaisesRegex(ValueError, "backup index hash mismatch"):
            self.rollback(write=True)
        (self.backup / release.BACKUP_HTML).write_bytes(backed_up)
        self.index.write_bytes(bad)
        with self.assertRaisesRegex(ValueError, "changed since this release"):
            self.rollback(write=True)
        self.assertEqual(self.index.read_bytes(), bad)

    def loopback(self, broken):
        def respond(handler):
            data = self.index.read_bytes()
            if handler.path == "/redirect":
                handler.send_response(302)
                handler.send_header("Location", "https://example.com/")
                handler.end_headers()
                return
            if broken and release.sha(data) == self.expected:
                data = b"not the deployed HTML"
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)

        class Handler(BaseHTTPRequestHandler):
            do_GET = respond
            def log_message(self, *_):
                pass

        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("local loopback listening not allowed in this sandbox")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_real_loopback_verifies_live_hash_and_blocks_redirects(self):
        url = self.loopback(False)
        with self.assertRaisesRegex(ValueError, "numeric loopback"):
            release.check_local_http("http://example.com/", self.expected)
        with self.assertRaisesRegex(ValueError, "HTTP 302"):
            release.check_local_http(url + "/redirect", self.expected)
        self.assertTrue(self.apply(write=True, health_url=url + "/")["http_verified"])
        self.assertTrue(self.rollback(write=True, health_url=url + "/")["http_verified"])

    def test_real_loopback_wrong_hash_restores_old_index(self):
        url = self.loopback(True)
        with self.assertRaisesRegex(RuntimeError, "previous index restored and verified"):
            self.apply(write=True, health_url=url + "/")
        self.assertEqual(self.index.read_bytes(), OLD)
        self.assertEqual((self.backup / release.BACKUP_HTML).read_bytes(), OLD)
        self.assertEqual(self.archive.read_bytes(), ARCHIVE)


if __name__ == "__main__":
    unittest.main()
