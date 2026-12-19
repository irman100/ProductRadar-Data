#!/usr/bin/env python3
"""Stage and explicitly install one verified Product Radar HTML file on Linux.

No host discovery, access credentials, Docker operation, or external network
lookup. Legacy remote data and links remain as before; the research UI,
calculator, and research snapshot are embedded in the installed index.
"""
import argparse
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys
from urllib.parse import urlsplit


PAGES = {
    "main": ("docs/index.html", "./assets/"),
    "procurement": ("web/procurement/index.html", "../../docs/assets/"),
}
STEMS = ("radar-research", "radar-calculator")
ASSET_FILES = tuple(f"docs/assets/{stem}.{ext}" for stem in STEMS for ext in ("css", "js"))
DATA_FILE = "docs/assets/radar-data.json"
ICONS = {"icon.svg": "image/svg+xml", "icon-192.png": "image/png"}
MAX_BYTES = 16 * 1024 * 1024
LIMIT_JSON = 128 * 1024
CHUNK = 64 * 1024
BACKUP_HTML = "previous-index.html"
BACKUP_META = "backup.json"
HASH = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
SERVICE_WORKER = "if('serviceWorker' in navigator)window.addEventListener('load',()=>navigator.serviceWorker.register('./sw.js').catch(()=>{}));"


def need(ok, explanation):
    if not ok:
        raise ValueError(explanation)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def is_ancestor(parent, child):
    return child == parent or parent in child.parents


def checked_path(raw, *, terminal):
    p = Path(raw)
    need(".." not in p.parts, f"path may not contain '..': {p}")
    p = p.absolute()
    previous = Path(p.anchor)
    for i, part in enumerate(p.parts[1:], 1):
        previous /= part
        end = i == len(p.parts) - 1
        try:
            s = previous.lstat()
        except FileNotFoundError:
            if end and terminal == "new":
                return p
            raise
        need(not stat.S_ISLNK(s.st_mode), f"symbolic link refused: {previous}")
        if end:
            if terminal == "new":
                raise FileExistsError(f"refusing to overwrite: {previous}")
            if terminal == "file":
                need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, f"expected regular non-hardlinked file: {previous}")
            if terminal == "dir":
                need(stat.S_ISDIR(s.st_mode), f"expected directory: {previous}")
        else:
            need(stat.S_ISDIR(s.st_mode), f"parent is not a directory: {previous}")
    need(terminal == "dir" or p != Path(p.anchor), "invalid root path")
    return p


def read_fd(fd, max_size=MAX_BYTES):
    s = os.fstat(fd)
    need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "expected a regular non-hardlinked file")
    need(s.st_size <= max_size, "file exceeds release size limit")
    os.lseek(fd, 0, os.SEEK_SET)
    result = bytearray()
    while len(result) <= max_size:
        block = os.read(fd, min(CHUNK, max_size + 1 - len(result)))
        if not block:
            break
        result.extend(block)
    need(len(result) <= max_size, "file exceeds release size limit")
    return bytes(result)


def read_file(root, name, maximum=MAX_BYTES):
    fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        return read_fd(fd, maximum)
    finally:
        os.close(fd)


def write_all(fd, content):
    remaining = memoryview(content)
    while remaining:
        n = os.write(fd, remaining)
        if n <= 0:
            raise OSError("short write")
        remaining = remaining[n:]


def write_new(path, data, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def git(repo, *args):
    env = {
        "PATH": os.environ.get("PATH", os.defpath), "LANG": "C",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        p = subprocess.run(["git", "-C", str(repo), *args], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=30)
    except subprocess.TimeoutExpired as e:
        raise ValueError("timed out reading local Git objects") from e
    need(p.returncode == 0, "could not read exact objects from the local Git checkout")
    return p.stdout


def blob(repo, commit, file):
    record = git(repo, "ls-tree", "-z", commit, "--", file)
    m = re.fullmatch(rb"100(?:644|755) blob ([a-f0-9]{40}|[a-f0-9]{64})\t([^\x00]+)\x00", record)
    need(m and m[2] == file.encode(), f"missing or non-regular allowlisted Git path: {file}")
    object_id = m[1].decode()
    size = int(git(repo, "cat-file", "-s", object_id))
    need(0 < size <= MAX_BYTES, f"invalid blob size: {file}")
    data = git(repo, "cat-file", "blob", object_id)
    need(len(data) == size, f"wrong blob size: {file}")
    hasher = hashlib.sha1 if len(object_id) == 40 else hashlib.sha256
    git_hash = hasher(f"blob {size}\0".encode() + data).hexdigest()
    need(git_hash == object_id, f"blob verification failed: {file}")
    return data


def single(text, marker, replacement):
    need(text.count(marker) == 1, f"unexpected number of occurrences of page marker: {marker}")
    return text.replace(marker, replacement, 1)


def pack(repo, commit, page):
    need(page in PAGES, "page must be main or procurement")
    entry, prefix = PAGES[page]
    names = [entry, DATA_FILE, *ASSET_FILES]
    if page == "main":
        names.extend("docs/" + f for f in ICONS)
    files = {f: blob(repo, commit, f) for f in names}
    text = files[entry].decode("utf-8")
    profit_marker = f'<script defer src="{prefix}radar-profit-view.js"></script>'
    has_profit = profit_marker in text
    if has_profit:
        files["docs/assets/radar-profit-view.js"] = blob(repo, commit, "docs/assets/radar-profit-view.js")
        text = single(text, profit_marker, "")
    need('<div id="radar-research"' in text, "research panel marker missing")
    if page == "main":
        text, removed = re.subn(r'<link rel="manifest"[^>]+>', "", text)
        need(removed == 1, "expected one catalog manifest link")
        text = single(text, SERVICE_WORKER, "")
        for filename, mime in ICONS.items():
            value = "data:" + mime + ";base64," + base64.b64encode(files["docs/" + filename]).decode()
            text = single(text, f'href="./{filename}"', 'href="' + value + '"')
    for stem in STEMS:
        css = files[f"docs/assets/{stem}.css"].decode("utf-8")
        need("</style" not in css.casefold(), "unsafe stylesheet terminator in committed asset")
        text = single(text, f'<link rel="stylesheet" href="{prefix}{stem}.css">', "<style>" + css + "</style>")
    text = single(text, f'<script defer src="{prefix}radar-calculator.js"></script>', "")
    text = single(text, f'<script defer src="{prefix}radar-research.js" data-radar-assets="{prefix}"></script>', "")
    payload = json.loads(files[DATA_FILE].decode("utf-8"))
    need(isinstance(payload, dict) and payload, "invalid embedded research dataset")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for ch in "<>&":
        data = data.replace(ch, r"\u%04x" % ord(ch))
    inline = ['<script type="application/json" id="radar-embedded-data">' + data + "</script>"]
    for stem in (("radar-calculator", "radar-profit-view", "radar-research") if has_profit else ("radar-calculator", "radar-research")):
        code = files[f"docs/assets/{stem}.js"].decode("utf-8")
        need("</script" not in code.casefold(), "unsafe script terminator in committed asset")
        inline.append('<script data-radar-assets="./">' + code + "</script>")
    inline.append(f"<!-- product-radar-release {page} {commit} -->")
    text = single(text, "</body>", "".join(inline) + "</body>")
    packaged = text.encode("utf-8")
    need(len(packaged) <= MAX_BYTES, "packed HTML too large")
    return packaged, {name: sha(data) for name, data in files.items()}


def stage_release(repo, commit, page, destination):
    need(isinstance(commit, str) and COMMIT.fullmatch(commit), "provide the complete lowercase trusted Git commit SHA (not a branch/tag)")
    repo = checked_path(repo, terminal="dir")
    need(git(repo, "cat-file", "-t", commit).strip() == b"commit", "trusted SHA must identify a local commit")
    output = checked_path(destination, terminal="new")
    html, inputs = pack(repo, commit, page)
    meta = {"format": 1, "commit": commit, "page": page, "index_sha256": sha(html), "index_bytes": len(html), "inputs_sha256": inputs}
    output.mkdir(mode=0o700)
    # A failed write leaves a non-runnable partial directory; check refuses it.
    write_new(output / "index.html", html)
    write_new(output / "release.json", json_bytes(meta))
    sync_dir(output)
    sync_dir(output.parent)
    _, verified = verify_stage(output, meta["index_sha256"])
    return {"status": "staged_only", "stage": str(output), **verified}


def verify_stage(stage, expected=None):
    stage = checked_path(stage, terminal="dir")
    html = read_file(stage, "index.html")
    meta = json.loads(read_file(stage, "release.json", LIMIT_JSON))
    need(isinstance(meta, dict) and meta.get("format") == 1 and isinstance(meta.get("page"), str) and meta["page"] in PAGES
         and isinstance(meta.get("commit"), str) and COMMIT.fullmatch(meta["commit"]), "invalid staged release manifest")
    need(meta.get("index_sha256") == sha(html) and meta.get("index_bytes") == len(html), "staged HTML differs from release manifest")
    if expected is not None:
        need(isinstance(expected, str) and HASH.fullmatch(expected) and expected == meta["index_sha256"],
             "staged HTML differs from independently trusted SHA-256")
    marker = f'<!-- product-radar-release {meta["page"]} {meta["commit"]} -->'.encode()
    need(html[:400].lower().find(b"<html") >= 0 and html.count(marker) == 1 and html.count(b'id="radar-embedded-data"') == 1,
         "unexpected staged HTML format")
    return html, meta


def live_paths(public_root, index, backup, *, new_backup):
    root = checked_path(public_root, terminal="dir")
    live = checked_path(index, terminal="file")
    need(live.name == "index.html" and is_ancestor(root, live.parent), "index.html must be inside the explicitly selected public root")
    vault = checked_path(backup, terminal="new" if new_backup else "dir")
    need(not is_ancestor(root, vault) and not is_ancestor(vault, root), "backup must be outside and separate from the public root")
    return root, live, vault


def file_key(st):
    return st.st_dev, st.st_ino


def open_live(parent_fd, name, mode):
    flag = os.O_RDWR if mode == "inplace" else os.O_RDONLY
    return os.open(name, flag | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)


def verify_live_fd(parent_fd, name, fd):
    st = os.fstat(fd)
    entry = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    need(file_key(st) == file_key(entry) and stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "live index identity changed")
    need(not stat.S_IMODE(st.st_mode) & 0o7000, "special mode bits on live file are not supported")
    return st


@contextmanager
def locked_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # Directory lock coordinates this installer/rollback, not other writers.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def on_disk(parent_fd, name):
    fd = open_live(parent_fd, name, "atomic")
    try:
        return read_fd(fd), verify_live_fd(parent_fd, name, fd)
    finally:
        os.close(fd)


def check_local_http(url, expected):
    if url is None:
        return
    try:
        u = urlsplit(url)
        address = ipaddress.ip_address(u.hostname or "")
        port = u.port
    except (ValueError, TypeError) as e:
        raise ValueError("health URL must use a numeric loopback address") from e
    need(u.scheme == "http" and address.is_loopback and not u.username and not u.password and not u.fragment,
         "health URL must be plain loopback HTTP without credentials or fragment")
    conn = http.client.HTTPConnection(str(address), port, timeout=5)
    try:
        target = (u.path or "/") + (("?" + u.query) if u.query else "")
        conn.request("GET", target, headers={"Accept-Encoding": "identity", "Cache-Control": "no-store, no-cache"})
        response = conn.getresponse()
        need(response.status == 200 and response.getheader("Content-Encoding", "identity") == "identity",
             f"loopback health failed: HTTP {response.status} or unexpected encoding")
        body = response.read(MAX_BYTES + 1)
        need(len(body) <= MAX_BYTES and sha(body) == expected, "loopback health index SHA-256 mismatch")
    finally:
        conn.close()


def backup_current(vault, root, index, content, installed_sha, mode):
    data = {"format": 1, "public_root": str(root), "index": str(index), "mode": mode,
            "original_sha256": sha(content), "original_bytes": len(content), "installed_sha256": installed_sha}
    vault.mkdir(mode=0o700)
    write_new(vault / BACKUP_HTML, content)
    write_new(vault / BACKUP_META, json_bytes(data))
    sync_dir(vault)
    sync_dir(vault.parent)
    saved, meta = verify_backup(vault, root, index, mode)
    need(saved == content, "backup readback differs")
    return meta


def verify_backup(vault, root, index, mode):
    data = json.loads(read_file(vault, BACKUP_META, LIMIT_JSON))
    need(isinstance(data, dict) and data.get("format") == 1, "invalid backup manifest")
    need((data.get("public_root"), data.get("index"), data.get("mode")) == (str(root), str(index), mode),
         "backup belongs to a different index, root or replacement mode")
    installed = data.get("installed_sha256")
    need(isinstance(installed, str) and HASH.fullmatch(installed), "invalid installed hash in backup")
    old = read_file(vault, BACKUP_HTML)
    need(data.get("original_sha256") == sha(old) and data.get("original_bytes") == len(old), "backup index hash mismatch")
    return old, data


def write_live(parent_fd, name, fd, content, mode, state):
    st = verify_live_fd(parent_fd, name, fd)
    need(file_key(st) == state["owner"], "refusing to replace an unexpected live inode")
    if mode == "inplace":
        # Docker single-file bind mounts see this inode. This path is not atomic.
        os.lseek(fd, 0, os.SEEK_SET)
        state["modified"] = True
        write_all(fd, content)
        os.ftruncate(fd, len(content))
        os.fsync(fd)
        verify_live_fd(parent_fd, name, fd)
        return
    temp = ".radar-stage-" + secrets.token_hex(16)
    tmp = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
    try:
        write_all(tmp, content)
        new_st = os.fstat(tmp)
        if (st.st_uid, st.st_gid) != (new_st.st_uid, new_st.st_gid):
            os.fchown(tmp, st.st_uid, st.st_gid)
        os.fchmod(tmp, stat.S_IMODE(st.st_mode))
        # Preserve ACLs/labels when possible; if unsupported or unprivileged,
        # abort before renaming any live file rather than silently dropping them.
        for attr in os.listxattr(fd):
            os.setxattr(tmp, attr, os.getxattr(fd, attr))
        os.fsync(tmp)
        verify_live_fd(parent_fd, name, fd)
        new_key = file_key(os.fstat(tmp))
        # Record the new inode before a graceful interrupt can arrive after rename.
        blocked = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
        try:
            os.replace(temp, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            state["owner"] = new_key
            state["modified"] = True
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, blocked)
        os.fsync(parent_fd)
    finally:
        os.close(tmp)
        try:
            os.unlink(temp, dir_fd=parent_fd)
        except FileNotFoundError:
            pass


def transact(parent_fd, name, fd, initial, target, mode, health_url, backup_hint):
    state = {"owner": file_key(verify_live_fd(parent_fd, name, fd)), "modified": False}
    need(read_fd(fd) == initial, "live content changed before replacement")
    try:
        write_live(parent_fd, name, fd, target, mode, state)
        content, st = on_disk(parent_fd, name)
        need(content == target and file_key(st) == state["owner"], "installed index failed local readback")
        check_local_http(health_url, sha(target))
    except BaseException as exc:
        if not state["modified"]:
            raise
        try:
            current_fd = open_live(parent_fd, name, mode)
            try:
                write_live(parent_fd, name, current_fd, initial, mode, state)
            finally:
                os.close(current_fd)
            content, st = on_disk(parent_fd, name)
            need(content == initial and file_key(st) == state["owner"], "restored index failed local readback")
        except BaseException as restore:
            raise RuntimeError(f"release failed ({exc}); automatic restoration also failed ({restore}); use backup {backup_hint}") from restore
        try:
            check_local_http(health_url, sha(initial))
        except BaseException as health:
            raise RuntimeError(f"release failed ({exc}); previous bytes restored on disk but loopback health still fails ({health}); backup: {backup_hint}") from health
        raise RuntimeError(f"release failed ({exc}); previous index restored and verified; backup: {backup_hint}") from exc


def install_release(stage, expected, public_root, index, backup, mode, *, write=False, health_url=None):
    need(expected is not None, "apply requires an independently trusted --expected-sha256")
    staged, release = verify_stage(stage, expected)
    root, live, vault = live_paths(public_root, index, backup, new_backup=True)
    package = checked_path(stage, terminal="dir")
    need(not is_ancestor(root, package) and not is_ancestor(package, root), "staging must be separate from public root")
    need(not is_ancestor(package, vault) and not is_ancestor(vault, package), "backup must be separate from staging")
    need(mode in {"atomic", "inplace"}, "unknown replacement mode")
    with locked_directory(live.parent) as directory:
        fd = open_live(directory, live.name, mode if write else "atomic")
        try:
            verify_live_fd(directory, live.name, fd)
            current = read_fd(fd)
            need(b"<html" in current[:400].lower(), "live index does not look like HTML")
            if release["page"] == "procurement":
                archive = live.parent / "catalog-archive.html"
                checked_path(archive, terminal="file")
                need(b"<html" in read_file(archive.parent, archive.name)[:400].lower(), "live procurement catalog archive is not HTML")
            digest = sha(current)
            check_local_http(health_url, digest)
            details = {"old_sha256": digest, "new_sha256": expected, "live_index": str(live), "mode": mode, "backup": str(vault)}
            if digest == expected:
                return {"status": "already_current", **details}
            if not write:
                return {"status": "dry_run_no_changes", **details}
            backup_current(vault, root, live, current, expected, mode)
            transact(directory, live.name, fd, current, staged, mode, health_url, vault)
            return {"status": "installed_verified", "http_verified": health_url is not None, **details}
        finally:
            os.close(fd)


def restore_release(public_root, index, backup, mode, *, write=False, health_url=None):
    root, live, vault = live_paths(public_root, index, backup, new_backup=False)
    old, source = verify_backup(vault, root, live, mode)
    need(mode in {"atomic", "inplace"}, "unknown replacement mode")
    with locked_directory(live.parent) as directory:
        fd = open_live(directory, live.name, mode if write else "atomic")
        try:
            verify_live_fd(directory, live.name, fd)
            now = read_fd(fd)
            current_sha = sha(now)
            check_local_http(health_url, current_sha)
            details = {"current_sha256": current_sha, "restore_sha256": source["original_sha256"], "live_index": str(live), "mode": mode, "backup": str(vault)}
            if current_sha == source["original_sha256"]:
                return {"status": "already_restored", **details}
            need(current_sha == source["installed_sha256"], "live index has changed since this release; refusing rollback")
            if not write:
                return {"status": "dry_run_no_changes", **details}
            transact(directory, live.name, fd, now, old, mode, health_url, vault)
            return {"status": "rolled_back_verified", "http_verified": health_url is not None, **details}
        finally:
            os.close(fd)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    stage = subs.add_parser("stage")
    stage.add_argument("--repo", type=Path, required=True)
    stage.add_argument("--commit", required=True)
    stage.add_argument("--page", choices=PAGES, required=True)
    stage.add_argument("--stage", type=Path, required=True)
    check = subs.add_parser("check")
    check.add_argument("--stage", type=Path, required=True)
    check.add_argument("--expected-sha256")
    apply = subs.add_parser("apply")
    apply.add_argument("--stage", type=Path, required=True)
    apply.add_argument("--expected-sha256", required=True)
    rollback = subs.add_parser("rollback")
    for p in (apply, rollback):
        p.add_argument("--public-root", type=Path, required=True)
        p.add_argument("--index", type=Path, required=True)
        p.add_argument("--backup", type=Path, required=True)
        p.add_argument("--mode", choices=("atomic", "inplace"), required=True)
        p.add_argument("--health-url", help="optional numeric loopback HTTP URL serving the raw index")
        p.add_argument("--write", action="store_true", help="explicitly authorize index replacement (otherwise dry run)")
    cfg = cli.parse_args(argv)
    if cfg.action in {"apply","rollback"} and cfg.write and not cfg.health_url:
        cli.error("--write requires --health-url; verify the existing route before making changes")
    try:
        if cfg.action == "stage":
            result = stage_release(cfg.repo, cfg.commit, cfg.page, cfg.stage)
        elif cfg.action == "check":
            _, meta = verify_stage(cfg.stage, cfg.expected_sha256)
            result = {"status": "stage_verified", **meta}
        elif cfg.action == "apply":
            result = install_release(cfg.stage, cfg.expected_sha256, cfg.public_root, cfg.index, cfg.backup,
                                     cfg.mode, write=cfg.write, health_url=cfg.health_url)
        else:
            result = restore_release(cfg.public_root, cfg.index, cfg.backup, cfg.mode,
                                     write=cfg.write, health_url=cfg.health_url)
        sys.stdout.buffer.write(json_bytes(result))
    except (ValueError, OSError, RuntimeError, http.client.HTTPException, KeyboardInterrupt) as e:
        print(f"Orange Pi release: {e}", file=sys.stderr)
        return 2
    return 0


def _stop(signum, _frame):
    raise KeyboardInterrupt(f"received signal {signum}")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    raise SystemExit(main())
