#!/usr/bin/env python3
"""Stage and explicitly replace a multi-file Product Radar release on Linux.

Only trusted local Git objects are staged. This script never restarts Docker,
changes a proxy/firewall, connects by SSH, or executes files from the commit.
"""
import argparse
from datetime import datetime
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sys
from urllib.parse import urlsplit

if __package__:
    from . import radar_orangepi_release as legacy
else:
    import radar_orangepi_release as legacy


ORANGE_ROOT = "/home/dockeruser/product-radar-public"
ORANGE_HEALTH = "http://10.77.0.2:8766/"
BASE_FILES = (
    "radar-research.css", "radar-calculator.css", "radar-calculator.js",
    "radar-research.js", "radar-data.json",
)
OPTIONAL_PROFIT = "radar-profit-view.js"
STABLE = ("index.html", "manifest.webmanifest", "icon.svg", "icon-192.png", "icon-512.png", "sw.js")
SW = b"""/* Product Radar migration: retire only this registration and known app cache keys. */
const OLD_RADAR_CACHES = ['product-radar-shell-v1', 'product-radar-shell-v2', 'product-radar-shell-v3', 'product-radar-shell-v4'];
self.addEventListener('install', event => { event.waitUntil(self.skipWaiting()); });
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const scope = self.registration.scope;
    for (const name of OLD_RADAR_CACHES) {
      if (!(await caches.has(name))) continue;
      const cache = await caches.open(name);
      const requests = await cache.keys();
      if (requests.length && requests.every(request => request.url.startsWith(scope))) await caches.delete(name);
    }
    await self.clients.claim();
    await self.registration.unregister();
  })());
});
self.addEventListener('fetch', event => {
  if (event.request.method === 'GET' && event.request.mode === 'navigate' &&
      event.request.url.startsWith(self.registration.scope)) {
    event.respondWith(fetch(event.request, {cache: 'no-store'}));
  }
});
"""
MIGRATION = """<script>
/* Update only a known existing worker. Never create a new registration. */
if ('serviceWorker' in navigator && location.protocol !== 'file:') {
  const radarOldScope = new URL('./', location.href).href;
  const radarWorkerURL = new URL('./sw.js', location.href).href;
  navigator.serviceWorker.getRegistration(radarOldScope).then(registration => {
    if (registration && registration.scope === radarOldScope &&
        registration.active && registration.active.scriptURL === radarWorkerURL) {
      return registration.update();
    }
  }).catch(() => {});
}
</script>"""
MIME = {
    ".html": {"text/html"},
    ".css": {"text/css"},
    ".js": {"text/javascript", "application/javascript"},
    ".json": {"application/json"},
    ".svg": {"image/svg+xml"},
    ".png": {"image/png"},
    ".webmanifest": {"application/manifest+json", "application/json"},
}


need = legacy.need
sha = legacy.sha
checked = legacy.checked_path
json_bytes = legacy.json_bytes


def unique_json(raw):
    def pairs(items):
        result = {}
        for k, v in items:
            need(k not in result, "duplicate JSON key: " + k)
            result[k] = v
        return result

    def reject(s):
        raise ValueError(f"non-standard JSON constant: {s}")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject)


def validate_data(data):
    payload = unique_json(data)
    need(isinstance(payload, dict) and payload.get("schema_version") == 1, "invalid Product Radar research schema")
    need(isinstance(payload.get("runs"), list) and payload["runs"], "research dataset has no observed runs")
    need(isinstance(payload.get("research"), dict) and isinstance(payload["research"].get("items"), list),
         "China research evidence is missing")
    need(isinstance(payload.get("photos"), dict) and isinstance(payload.get("cny"), dict), "research photos or CNY metadata missing")
    need(isinstance(payload.get("research_file"), str) and payload["research_file"].startswith("data/research/china/"),
         "research dataset has unexpected origin")
    for run in payload["runs"]:
        need(isinstance(run, dict) and isinstance(run.get("observations"), list), "malformed observation run")
        for item in run["observations"]:
            need(isinstance(item, dict) and isinstance(item.get("sku"), str), "malformed observed item")


def release_files(repo, commit, page, require_profit=False):
    repo = checked(repo, terminal="dir")
    need(isinstance(commit, str) and legacy.COMMIT.fullmatch(commit), "provide an exact full trusted Git SHA")
    need(page in legacy.PAGES, "page must be main or procurement")
    need(legacy.git(repo, "cat-file", "-t", commit).strip() == b"commit", "SHA is not a local commit")
    commit_stamp = legacy.git(repo, "show", "-s", "--format=%cI", "--no-show-signature", commit).decode("ascii").strip()
    committed = datetime.fromisoformat(commit_stamp)
    need(committed.tzinfo is not None, "Git commit timestamp has no timezone")
    dated = committed.date().isoformat()
    source_html, prefix = legacy.PAGES[page]
    names = [name for name in BASE_FILES]
    profit_present = bool(legacy.git(repo, "ls-tree", "-z", commit, "--", f"docs/assets/{OPTIONAL_PROFIT}"))
    need(profit_present or not require_profit, "trusted commit does not contain the Profit Radar view")
    if profit_present:
        names.append(OPTIONAL_PROFIT)
    inputs = [source_html, "docs/manifest.webmanifest", "docs/icon.svg", "docs/icon-192.png", "docs/icon-512.png", "docs/sw.js"]
    inputs.extend(f"docs/assets/{name}" for name in names)
    raw = {name: legacy.blob(repo, commit, name) for name in inputs}
    validate_data(raw["docs/assets/radar-data.json"])
    manifest = unique_json(raw["docs/manifest.webmanifest"])
    need(isinstance(manifest, dict) and isinstance(manifest.get("icons"), list), "invalid web manifest JSON")
    icons = {"./icon.svg", "./icon-192.png", "./icon-512.png"}
    need({i.get("src") for i in manifest["icons"] if isinstance(i, dict)} == icons, "unexpected manifest icon paths")
    need(manifest.get("scope") == "./" and str(manifest.get("start_url")).startswith("./?"), "unexpected PWA start URL/scope")
    manifest["shortcuts"] = [{"name": "Исследование рынка", "url": "./#radar-research",
                               "icons": [{"src": "./icon-192.png", "sizes": "192x192", "type": "image/png"}]}]
    html = raw[source_html].decode("utf-8")
    need('id="radar-research"' in html, "missing source research panel")
    bundle_prefix = f"./radar-releases/{commit}/"
    for filename in names:
        if filename.endswith(".json"):
            continue
        marker = prefix + filename
        if filename == OPTIONAL_PROFIT and marker not in html:
            # Legacy variants may not include the new view; do not silently
            # install a staged Profit bundle without wiring its selected page.
            raise ValueError("Profit Radar asset is present but not referenced by the chosen index")
        html = legacy.single(html, marker, bundle_prefix + filename)
    html = legacy.single(html, f'data-radar-assets="{prefix}"', f'data-radar-assets="{bundle_prefix}"')
    html = html.replace(legacy.SERVICE_WORKER, "")
    need(not re.search(r"serviceWorker\s*\.\s*register\s*\(", html), "unknown service worker registration in source page")
    if page == "procurement":
        html = legacy.single(html, "</head>", '<link rel="manifest" href="./manifest.webmanifest"><link rel="icon" href="./icon.svg"></head>')
    release_label = (f'<p id="radar-release-version" style="padding:.5rem 1rem;margin:0;font:small system-ui;overflow-wrap:anywhere">'
                     f'Релиз Product Radar от {dated} · <code>{commit}</code></p>')
    html = legacy.single(html, "</header>", "</header>" + release_label)
    html = legacy.single(html, "</body>", MIGRATION + "</body>")
    payload = {"index.html": html.encode("utf-8"), "manifest.webmanifest": json_bytes(manifest), "sw.js": SW}
    payload.update({icon[2:]: raw["docs/" + icon[2:]] for icon in icons})
    payload.update({f"radar-releases/{commit}/{name}": raw[f"docs/assets/{name}"] for name in names})
    meta = {
        "format": 1, "commit": commit, "commit_at": committed.isoformat(), "page": page,
        "profit_view": profit_present, "files": {name: sha(data) for name, data in payload.items()},
        "source_sha256": {name: sha(data) for name, data in raw.items()},
    }
    return payload, meta


def stage_bundle(repo, commit, page, destination, *, require_profit=False):
    output = checked(destination, terminal="new")
    payload, meta = release_files(repo, commit, page, require_profit)
    output.mkdir(mode=0o700)
    for name, data in payload.items():
        dest = output / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_new(dest, data)
    encoded = json_bytes(meta)
    legacy.write_new(output / "release.json", encoded)
    dirs = {output, (output / "radar-releases"), (output / "radar-releases" / commit)}
    for directory in sorted(dirs, key=lambda p: -len(p.parts)):
        legacy.sync_dir(directory)
    legacy.sync_dir(output.parent)
    verify_bundle(output, sha(encoded))
    return {"status": "staged_only", "stage": str(output), "manifest_sha256": sha(encoded), **meta}


def expected_paths(meta):
    need(isinstance(meta, dict) and meta.get("format") == 1, "invalid bundle manifest")
    commit, page = meta.get("commit"), meta.get("page")
    need(isinstance(commit, str) and legacy.COMMIT.fullmatch(commit) and isinstance(page, str) and page in legacy.PAGES,
         "invalid release SHA or page")
    need(type(meta.get("profit_view")) is bool, "invalid Profit Radar flag")
    names = list(BASE_FILES) + ([OPTIONAL_PROFIT] if meta["profit_view"] else [])
    files = set(STABLE) | {f"radar-releases/{commit}/{f}" for f in names}
    need(isinstance(meta.get("files"), dict) and set(meta["files"]) == files, "manifest contains unexpected or missing paths")
    need(all(isinstance(x, str) and legacy.HASH.fullmatch(x) for x in meta["files"].values()), "invalid bundled file hash")
    return commit, names


def verify_bundle(directory, expected=None):
    stage = checked(directory, terminal="dir")
    raw = legacy.read_file(stage, "release.json", legacy.LIMIT_JSON)
    if expected is not None:
        need(isinstance(expected, str) and legacy.HASH.fullmatch(expected) and sha(raw) == expected,
             "bundle manifest differs from the independently trusted SHA-256")
    meta = unique_json(raw)
    commit, names = expected_paths(meta)
    need({p.name for p in stage.iterdir()} == set(STABLE) | {"release.json", "radar-releases"},
         "unexpected files in stage directory")
    release_root = checked(stage / "radar-releases", terminal="dir")
    need({p.name for p in release_root.iterdir()} == {commit}, "unexpected versioned release directory")
    release_dir = checked(release_root / commit, terminal="dir")
    need({p.name for p in release_dir.iterdir()} == set(names), "unexpected files in staged versioned assets")
    files = {}
    for name, digest in meta["files"].items():
        p = checked(stage / name, terminal="file")
        data = legacy.read_file(p.parent, p.name)
        need(sha(data) == digest, f"staged SHA-256 mismatch: {name}")
        files[name] = data
    validate_data(files[f"radar-releases/{commit}/radar-data.json"])
    need(f"./radar-releases/{commit}/".encode() in files["index.html"] and files["sw.js"] == SW,
         "missing versioned path or unsafe service worker")
    return files, meta, sha(raw)


def health_origin(url):
    need(isinstance(url, str), "explicit HTTP health URL required")
    if url == ORANGE_HEALTH:
        return "10.77.0.2", 8766
    try:
        u = urlsplit(url)
        address = ipaddress.ip_address(u.hostname or "")
        port = u.port or 80
    except (ValueError, TypeError) as exc:
        raise ValueError("use the exact Orange Pi health URL or a numeric loopback fixture") from exc
    need(address.is_loopback and u.scheme == "http" and u.path in {"", "/"} and
         not u.username and not u.password and not u.query and not u.fragment,
         "use the exact Orange Pi health URL or a numeric loopback fixture")
    return str(address), port


def http_file(origin, name, data, *, require_mime=False):
    conn = http.client.HTTPConnection(*origin, timeout=5)
    try:
        conn.request("GET", "/" if name == "index.html" else "/" + name,
                     headers={"Accept-Encoding": "identity", "Cache-Control": "no-store, no-cache"})
        res = conn.getresponse()
        if data is None:
            need(res.status in {404, 410}, f"old/missing HTTP file is not absent: {name} (HTTP {res.status})")
            return
        need(res.status == 200 and res.getheader("Content-Encoding", "identity") == "identity",
             f"HTTP file unavailable: {name} (HTTP {res.status} or unexpected encoding)")
        if require_mime:
            mime = res.getheader("Content-Type", "").partition(";")[0].strip().lower()
            need(mime in MIME[Path(name).suffix], f"wrong HTTP MIME type for {name}: {mime or 'missing'}")
        got = res.read(legacy.MAX_BYTES + 1)
        need(len(got) <= legacy.MAX_BYTES and sha(got) == sha(data), f"HTTP SHA-256 mismatch: {name}")
    finally:
        conn.close()


def optional(root, name):
    p = root / name
    try:
        checked(p, terminal="file")
    except FileNotFoundError:
        return None
    return legacy.read_file(p.parent, p.name)


def on_disk(root, files):
    for name, content in files.items():
        need(optional(root, name) == content, f"local SHA-256 mismatch: {name}")


def over_http(origin, files, *, mime=False):
    for name, content in files.items():
        http_file(origin, name, content, require_mime=mime)


def version_existing(root, commit, names, expected):
    top = root / "radar-releases"
    if top.exists() or top.is_symlink():
        checked(top, terminal="dir")
    directory = top / commit
    if not directory.exists() and not directory.is_symlink():
        return False
    checked(directory, terminal="dir")
    need({p.name for p in directory.iterdir()} == set(names), "existing immutable version directory has different contents")
    on_disk(root, expected)
    return True


def backup_bundle(vault, root, meta, mode, old, release_preexisting, after):
    vault.mkdir(mode=0o700)
    original_hashes = {k: (sha(v) if v is not None else None) for k, v in old.items()}
    for key, value in old.items():
        if value is not None:
            legacy.write_new(vault / key, value)
    new_meta = {
        "format": 1, "root": str(root), "mode": mode, "release": meta,
        "previous": original_hashes, "version_preexisting": release_preexisting,
        "installed": {k: sha(v) for k, v in after.items()},
    }
    legacy.write_new(vault / "backup.json", json_bytes(new_meta))
    legacy.sync_dir(vault)
    legacy.sync_dir(vault.parent)
    saved, _ = verify_backup(vault, root, mode)
    need(saved == old, "backup readback changed")


def verify_backup(vault, root, mode):
    meta = unique_json(legacy.read_file(vault, "backup.json", legacy.LIMIT_JSON))
    need(isinstance(meta, dict) and meta.get("format") == 1 and
         meta.get("root") == str(root) and meta.get("mode") == mode, "backup belongs to another root or installation mode")
    release = meta.get("release")
    commit, names = expected_paths(release)
    need(type(meta.get("version_preexisting")) is bool and meta.get("installed") == release["files"], "invalid backup release digest")
    previous = meta.get("previous")
    need(isinstance(previous, dict) and set(previous) == set(STABLE), "unexpected backed-up paths")
    need(all(x is None or (isinstance(x, str) and legacy.HASH.fullmatch(x)) for x in previous.values()) and
         previous["index.html"] is not None, "invalid previous hashes")
    need({p.name for p in vault.iterdir()} == {k for k, v in previous.items() if v is not None} | {"backup.json"},
         "backup contains unexpected files or is incomplete")
    current = {name: optional(vault, name) if digest is not None else None for name, digest in previous.items()}
    need(all((sha(current[n]) if current[n] is not None else None) == previous[n] for n in current),
         "backup data checksum mismatch")
    return current, meta


def asset_dir_create(root, commit, assets):
    top = root / "radar-releases"
    top.mkdir(mode=0o755, exist_ok=True)
    checked(top, terminal="dir")
    checked(top / commit, terminal="new")
    tmp = top / (".incoming-" + secrets.token_hex(16))
    tmp.mkdir(mode=0o755)
    try:
        for name, data in assets.items():
            legacy.write_new(tmp / Path(name).name, data, 0o644)
        legacy.sync_dir(tmp)
        checked(top / commit, terminal="new")
        os.rename(tmp, top / commit)
        legacy.sync_dir(top)
        legacy.sync_dir(root)
    finally:
        if tmp.is_dir():
            for name in assets:
                (tmp / Path(name).name).unlink(missing_ok=True)
            tmp.rmdir()


def asset_dir_remove(root, commit, assets):
    top = root / "radar-releases"
    version = top / commit
    if not version.exists() and not version.is_symlink():
        return
    checked(version, terminal="dir")
    on_disk(root, assets)
    need({p.name for p in version.iterdir()} == {Path(p).name for p in assets},
         "version directory changed; refusing removal")
    temp = top / (".removed-" + secrets.token_hex(16))
    os.rename(version, temp)
    try:
        for name in assets:
            (temp / Path(name).name).unlink()
        temp.rmdir()
    finally:
        legacy.sync_dir(top)


def stable_replace(root, lock_fd, name, body, mode):
    mode = mode if name == "index.html" else "atomic"
    old = optional(root, name)
    if old == body:
        return
    if body is None:
        need(name != "index.html", "live root index may not be removed")
        os.unlink(name, dir_fd=lock_fd)
        os.fsync(lock_fd)
    elif old is None:
        # Publish only after fsync, then use an exclusive hardlink to avoid
        # replacing a file that appeared after inspecting the current state.
        tmp = ".radar-new-" + secrets.token_hex(16)
        tmp_fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o644, dir_fd=lock_fd)
        try:
            legacy.write_all(tmp_fd, body)
            os.fsync(tmp_fd)
            os.link(tmp, name, src_dir_fd=lock_fd, dst_dir_fd=lock_fd, follow_symlinks=False)
        finally:
            os.close(tmp_fd)
            os.unlink(tmp, dir_fd=lock_fd)
            os.fsync(lock_fd)
    else:
        fd = legacy.open_live(lock_fd, name, mode)
        try:
            st = legacy.verify_live_fd(lock_fd, name, fd)
            need(legacy.read_fd(fd) == old, f"live file changed during replacement: {name}")
            state = {"owner": legacy.file_key(st), "modified": False}
            legacy.write_live(lock_fd, name, fd, body, mode, state)
        finally:
            os.close(fd)


def protection(public_root, backup, *, new, stage=None):
    root = checked(public_root, terminal="dir")
    checked(root / "index.html", terminal="file")
    vault = checked(backup, terminal="new" if new else "dir")
    need(not legacy.is_ancestor(root, vault) and not legacy.is_ancestor(vault, root), "backup must be private and separate from docroot")
    if stage is not None:
        stage = checked(stage, terminal="dir")
        for a, b in ((stage, root), (stage, vault)):
            need(not legacy.is_ancestor(a, b) and not legacy.is_ancestor(b, a), "staging must be separate from both docroot and backup")
    return root, vault


def reconcile_stable(root, lock, ordered_names, expected, target, mode, *, attempted=None):
    for name in ordered_names:
        need(optional(root, name) == expected[name], f"live file changed before operation: {name}")
        if expected[name] != target[name]:
            if attempted is not None:
                attempted.append(name)
            stable_replace(root, lock, name, target[name], mode)


def verify_state(root, origin, stable, versions, *, mime=False, archive=None):
    on_disk(root, stable)
    on_disk(root, versions)
    over_http(origin, stable, mime=mime)
    over_http(origin, versions, mime=mime)
    if archive is not None:
        on_disk(root, {"catalog-archive.html": archive})
        http_file(origin, "catalog-archive.html", archive)


def restore_attempted(root, lock, attempted, original, mode):
    # Index first so clients return to the previous immutable URL set. A
    # failed in-place write can leave partial index bytes on the same inode.
    for name in sorted(set(attempted), key=lambda k: k != "index.html"):
        stable_replace(root, lock, name, original[name], mode)


def apply_bundle(stage, expected, public_root, backup, mode, health_url, *, write=False):
    need(mode in {"atomic", "inplace"}, "unknown index replacement mode")
    need(expected is not None, "apply requires a trusted manifest SHA-256")
    new, meta, digest = verify_bundle(stage, expected)
    root, vault = protection(public_root, backup, new=True, stage=stage)
    origin = health_origin(health_url)
    commit, names = expected_paths(meta)
    versions = {k: v for k, v in new.items() if k not in STABLE}
    stable_new = {k: new[k] for k in STABLE}
    with legacy.locked_directory(root) as lock:
        old = {name: optional(root, name) for name in STABLE}
        need(old["index.html"] and b"<html" in old["index.html"][:400].lower(), "live index does not look like HTML")
        archive = None
        if meta["page"] == "procurement":
            archive = optional(root, "catalog-archive.html")
            need(archive and b"<html" in archive[:400].lower(), "procurement needs the existing catalog-archive.html")
        reused = version_existing(root, commit, names, versions)
        old_versions = versions if reused else dict.fromkeys(versions)
        # Compare the live index via existing Docker first, and prove that the
        # newly required routes are not an index fallback or unrelated endpoint.
        verify_state(root, origin, old, old_versions, archive=archive)
        report = {"live_root": str(root), "backup": str(vault), "commit": commit, "mode": mode,
                  "manifest_sha256": digest, "planned_http_files": len(new), "version_preexisting": reused}
        if old == stable_new and reused:
            verify_state(root, origin, stable_new, versions, mime=True, archive=archive)
            return {"status": "already_current_verified", **report}
        if not write:
            return {"status": "dry_run_no_changes", **report}

        backup_bundle(vault, root, meta, mode, old, reused, new)
        attempted = []
        try:
            if not reused:
                asset_dir_create(root, commit, versions)
            over_http(origin, versions, mime=True)
            pwa = ("manifest.webmanifest", "icon.svg", "icon-192.png", "icon-512.png")
            reconcile_stable(root, lock, pwa, old, stable_new, mode, attempted=attempted)
            over_http(origin, {name: stable_new[name] for name in pwa}, mime=True)
            reconcile_stable(root, lock, ("index.html", "sw.js"), old, stable_new, mode, attempted=attempted)
            verify_state(root, origin, stable_new, versions, mime=True, archive=archive)
        except BaseException as exc:
            try:
                restore_attempted(root, lock, attempted, old, mode)
                if not reused:
                    asset_dir_remove(root, commit, versions)
                verify_state(root, origin, old, old_versions, archive=archive)
            except BaseException as failed:
                raise RuntimeError(f"release failed ({exc}); rollback not verified ({failed}); private backup: {vault}") from failed
            raise RuntimeError(f"release failed ({exc}); previous files restored and HTTP-verified; private backup: {vault}") from exc
        return {"status": "installed_verified", "http_verified_files": len(new), **report}


def rollback_bundle(public_root, backup, mode, health_url, *, write=False):
    need(mode in {"atomic", "inplace"}, "unknown index replacement mode")
    root, vault = protection(public_root, backup, new=False)
    origin = health_origin(health_url)
    old, meta = verify_backup(vault, root, mode)
    commit, names = expected_paths(meta["release"])
    with legacy.locked_directory(root) as lock:
        now = {name: optional(root, name) for name in STABLE}
        archive = optional(root, "catalog-archive.html") if meta["release"]["page"] == "procurement" else None
        if meta["release"]["page"] == "procurement":
            need(archive is not None, "procurement needs the existing catalog-archive.html")
        paths = {f"radar-releases/{commit}/{name}" for name in names}
        versions = {name: optional(root, name) for name in sorted(paths)}
        removed = dict.fromkeys(versions)
        report = {"live_root": str(root), "backup": str(vault), "commit": commit, "mode": mode}
        target_versions = versions if meta["version_preexisting"] else removed
        if now == old and (meta["version_preexisting"] or versions == removed):
            if meta["version_preexisting"]:
                need(all(data is not None and sha(data) == meta["installed"][name] for name, data in versions.items()),
                     "preexisting version changed since the backups; refusing to alter it")
            verify_state(root, origin, old, target_versions, archive=archive)
            return {"status": "already_restored_verified", **report}
        merged = {**now, **versions}
        need(all(data is not None and sha(data) == meta["installed"][name] for name, data in merged.items()),
             "live files do not match installed release; refusing rollback")
        version_existing(root, commit, names, versions)
        verify_state(root, origin, now, versions, mime=True, archive=archive)
        if not write:
            return {"status": "dry_run_no_changes", **report}
        attempted = []
        try:
            reconcile_stable(root, lock, STABLE, now, old, mode, attempted=attempted)
            if not meta["version_preexisting"]:
                asset_dir_remove(root, commit, versions)
            verify_state(root, origin, old, target_versions, archive=archive)
        except BaseException as exc:
            try:
                if not version_existing(root, commit, names, versions):
                    asset_dir_create(root, commit, versions)
                restore_attempted(root, lock, attempted, now, mode)
                verify_state(root, origin, now, versions, mime=True, archive=archive)
            except BaseException as failed:
                raise RuntimeError(f"rollback failed ({exc}); installed release could not be restored ({failed}); backup: {vault}") from failed
            raise RuntimeError(f"rollback failed ({exc}); installed release restored and verified; backup: {vault}") from exc
        return {"status": "rolled_back_verified", **report}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    stage = subs.add_parser("stage")
    stage.add_argument("--repo", type=Path, required=True)
    stage.add_argument("--commit", required=True)
    stage.add_argument("--stage", type=Path, required=True)
    stage.add_argument("--page", choices=legacy.PAGES, required=True)
    stage.add_argument("--require-profit", action="store_true", help="reject a commit without the Profit Radar asset and index wiring")
    check = subs.add_parser("check")
    check.add_argument("--stage", type=Path, required=True)
    check.add_argument("--expected-manifest-sha256")
    apply = subs.add_parser("apply")
    apply.add_argument("--stage", type=Path, required=True)
    apply.add_argument("--expected-manifest-sha256", required=True)
    rollback = subs.add_parser("rollback")
    for p in (apply, rollback):
        p.add_argument("--public-root", type=Path, default=Path(ORANGE_ROOT))
        p.add_argument("--backup", type=Path, required=True)
        p.add_argument("--mode", choices=("atomic", "inplace"), required=True)
        p.add_argument("--health-url", required=True, help=f"exact {ORANGE_HEALTH}, or numeric loopback fixture")
        p.add_argument("--write", action="store_true", help="mutate live files (default is a dry-run)")
    args = cli.parse_args(argv)
    try:
        if args.action == "stage":
            result = stage_bundle(args.repo, args.commit, args.page, args.stage, require_profit=args.require_profit)
        elif args.action == "check":
            _, meta, digest = verify_bundle(args.stage, args.expected_manifest_sha256)
            result = {"status": "stage_verified", "manifest_sha256": digest, **meta}
        elif args.action == "apply":
            result = apply_bundle(args.stage, args.expected_manifest_sha256, args.public_root,
                                  args.backup, args.mode, args.health_url, write=args.write)
        else:
            result = rollback_bundle(args.public_root, args.backup, args.mode, args.health_url, write=args.write)
        sys.stdout.buffer.write(json_bytes(result))
    except (OSError, RuntimeError, ValueError, http.client.HTTPException, KeyboardInterrupt) as exc:
        print(f"Orange Pi bundle: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, legacy._stop)
    raise SystemExit(main())
