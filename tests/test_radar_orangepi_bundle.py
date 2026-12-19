from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

if sys.platform != "linux":
    raise unittest.SkipTest("Orange Pi static releases are tested on Linux only")

from scripts import radar_orangepi_bundle as bundle


ROOT = Path(__file__).resolve().parents[1]
OLD = b"<!doctype html><html><body>existing live index</body></html>"
ARCHIVE = b"<!doctype html><html><body>existing old catalog</body></html>"
PREVIOUS_SW = b"// existing worker"
PREVIOUS_ICON = b"<svg/>"


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = self.root / "public"
        self.public.mkdir()
        self.index = self.public / "index.html"
        self.index.write_bytes(OLD)
        (self.public / "catalog-archive.html").write_bytes(ARCHIVE)
        (self.public / "sw.js").write_bytes(PREVIOUS_SW)
        (self.public / "icon.svg").write_bytes(PREVIOUS_ICON)
        self.stage = self.root / "stage"
        self.report = bundle.stage_bundle(ROOT, self.head, "procurement", self.stage)
        self.manifest = self.report["manifest_sha256"]
        self.backup = self.root / "private-backup"
        self.assets = self.public / "radar-releases" / self.head

    @contextmanager
    def website(self, *, block_js=False, stale_index=False, wrong_mime=False, held=None):
        def do_GET(handler):
            name = handler.path.strip("/") or "index.html"
            path = self.public / name
            if not path.is_file() or (block_js and name.endswith("/radar-calculator.js")):
                handler.send_response(404)
                handler.end_headers()
                return
            if held is not None and name == "index.html":
                held.seek(0)
                data = held.read()
            else:
                data = path.read_bytes()
            if stale_index and name == "index.html":
                data = OLD
            mime = sorted(bundle.MIME.get(path.suffix, {"application/octet-stream"}))[0]
            if wrong_mime and name.endswith("/radar-calculator.js"):
                mime = "text/html"
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(data)))
            handler.send_header("Content-Type", mime)
            handler.end_headers()
            handler.wfile.write(data)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

        Handler.do_GET = do_GET
        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("loopback fixture cannot start inside this sandbox")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)

    def apply(self, url, *, mode="atomic", write=True):
        return bundle.apply_bundle(self.stage, self.manifest, self.public, self.backup, mode, url, write=write)

    def rollback(self, url, *, mode="atomic", write=True):
        return bundle.rollback_bundle(self.public, self.backup, mode, url, write=write)

    def assert_original(self):
        self.assertEqual(self.index.read_bytes(), OLD)
        self.assertEqual((self.public / "catalog-archive.html").read_bytes(), ARCHIVE)
        self.assertEqual((self.public / "sw.js").read_bytes(), PREVIOUS_SW)
        self.assertEqual((self.public / "icon.svg").read_bytes(), PREVIOUS_ICON)
        for name in ("manifest.webmanifest", "icon-192.png", "icon-512.png"):
            self.assertFalse((self.public / name).exists())
        self.assertFalse(self.assets.exists())

    def test_stage_real_checkout_deterministic_with_dated_version(self):
        again = bundle.stage_bundle(ROOT,self.head,"procurement",self.root/"stage2")
        self.assertEqual(again["manifest_sha256"],self.manifest)
        files, meta, _ = bundle.verify_bundle(self.stage,self.manifest)
        self.assertIn(self.head.encode(),files["index.html"])
        self.assertIn(meta["commit_at"][:10].encode(),files["index.html"])
        self.assertIn(f"./radar-releases/{self.head}/radar-research.js".encode(),files["index.html"])
        self.assertIn(b"./catalog-archive.html",files["index.html"])
        self.assertNotIn(b"serviceWorker.register",files["index.html"])
        version = files["index.html"].split(b"radar-release-version",1)[1].split(b"</p>",1)[0]
        self.assertNotIn(b"fetch(",version)
        migration = files["index.html"].split(b"/* Update only a known existing worker.",1)[1]
        self.assertNotIn(b"fetch(",migration)
        self.assertIn(b"self.registration.unregister()",files["sw.js"])
        self.assertIn(b"product-radar-shell-v4",files["sw.js"])
        self.assertIn(b"navigator.serviceWorker.getRegistration(radarOldScope)",files["index.html"])
        self.assertIn(b"registration.active.scriptURL === radarWorkerURL",files["index.html"])
        self.assertNotIn(b"caches.keys()",files["sw.js"])
        expected_count = 12 if meta["profit_view"] else 11
        self.assertEqual(len(files),expected_count)
        main = bundle.stage_bundle(ROOT,self.head,"main",self.root/"main")
        self.assertNotEqual(main["manifest_sha256"],self.manifest)

    def test_apply_and_rollback_restore_replaced_and_absent_files(self):
        with self.website() as url:
            self.assertEqual(self.apply(url,write=False)["status"],"dry_run_no_changes")
            self.assert_original()
            self.assertFalse(self.backup.exists())
            inode = self.index.stat().st_ino
            out = self.apply(url)
            self.assertEqual(out["status"],"installed_verified")
            self.assertEqual(out["http_verified_files"],len(self.report["files"]))
            self.assertNotEqual(self.index.stat().st_ino,inode)
            self.assertEqual((self.public / "catalog-archive.html").read_bytes(),ARCHIVE)
            self.assertEqual((self.backup / "index.html").read_bytes(),OLD)
            self.assertEqual((self.backup / "sw.js").read_bytes(),PREVIOUS_SW)
            m = json.loads((self.backup / "backup.json").read_bytes())
            self.assertIsNone(m["previous"]["manifest.webmanifest"])
            self.assertEqual(self.rollback(url,write=False)["status"],"dry_run_no_changes")
            self.assertEqual(self.rollback(url)["status"],"rolled_back_verified")
            self.assert_original()
            self.assertEqual(self.rollback(url)["status"],"already_restored_verified")
            with self.assertRaises(FileExistsError):
                self.apply(url)

    def test_unreachable_asset_rolls_back_before_index_switch(self):
        with self.website(block_js=True) as url:
            with self.assertRaisesRegex(RuntimeError,"previous files restored and HTTP-verified"):
                self.apply(url)
        self.assert_original()
        self.assertEqual((self.backup / "index.html").read_bytes(),OLD)

    def test_wrong_mime_rolls_back_before_index_switch(self):
        with self.website(wrong_mime=True) as url:
            with self.assertRaisesRegex(RuntimeError,"wrong HTTP MIME type"):
                self.apply(url)
        self.assert_original()

    def test_old_file_bind_mismatch_rolls_back_and_inplace_preserves_inode(self):
        with self.index.open("rb") as held:
            key = self.index.stat().st_ino
            with self.website(held=held) as url:
                with self.assertRaisesRegex(RuntimeError,"HTTP SHA-256 mismatch: index.html"):
                    self.apply(url)
                self.assert_original()
        # A fresh bind to the current inode is needed after the atomic test.
        other_backup = self.root / "second"
        self.backup = other_backup
        with self.index.open("rb") as held:
            key = self.index.stat().st_ino
            with self.website(held=held) as url:
                self.assertEqual(self.apply(url,mode="inplace")["status"],"installed_verified")
                self.assertEqual(self.index.stat().st_ino,key)
                self.assertEqual(self.rollback(url,mode="inplace")["status"],"rolled_back_verified")
                self.assertEqual(self.index.stat().st_ino,key)
        self.assert_original()

    def test_preexisting_version_retained_after_rollback(self):
        files, _, _ = bundle.verify_bundle(self.stage,self.manifest)
        versions = {k:v for k,v in files.items() if k not in bundle.STABLE}
        bundle.asset_dir_create(self.public,self.head,versions)
        with self.website() as url:
            self.assertTrue(self.apply(url)["version_preexisting"])
            self.assertEqual(self.rollback(url)["status"],"rolled_back_verified")
        self.assertEqual(self.index.read_bytes(),OLD)
        self.assertTrue(self.assets.is_dir())

    def test_refuses_untrusted_host_manifest_tamper_and_public_backup(self):
        for url in ("http://10.77.0.2:8766/no", "http://example.org/", "http://localhost:8766/", "https://127.0.0.1/"):
            with self.assertRaises(ValueError):
                bundle.health_origin(url)
        self.assertEqual(bundle.health_origin(bundle.ORANGE_HEALTH),("10.77.0.2",8766))
        with self.assertRaisesRegex(ValueError,"trusted SHA-256"):
            bundle.verify_bundle(self.stage,"f"*64)
        with self.website() as url:
            self.backup = self.public / "backup"
            with self.assertRaisesRegex(ValueError,"private and separate"):
                self.apply(url)
            asset = self.stage / "radar-releases" / self.head / "radar-data.json"
            asset.write_text("{}")
            with self.assertRaisesRegex(ValueError,"staged SHA-256 mismatch"):
                self.apply(url)
        self.assert_original()

    def test_source_data_validation(self):
        with self.assertRaisesRegex(ValueError,"duplicate JSON key"):
            bundle.unique_json(b'{"a":1,"a":2}')
        with self.assertRaisesRegex(ValueError,"invalid Product Radar research schema"):
            bundle.validate_data(b"{}")
        if not self.report["profit_view"]:
            with self.assertRaisesRegex(ValueError,"does not contain the Profit Radar"):
                bundle.stage_bundle(ROOT,self.head,"main",self.root/"require-profit",require_profit=True)


if __name__ == "__main__":
    unittest.main()
