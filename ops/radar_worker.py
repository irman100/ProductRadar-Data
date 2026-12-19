#!/usr/bin/env python3
"""Claim at most one fixed Product Radar job. No network-supplied commands."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

KINDS = frozenset({"import_observations", "profit_batch", "collect_wb_attended"})
OUTCOMES = {
    ("succeeded", "ok"), ("failed", "invalid_input"), ("failed", "local_error"),
    ("failed", "blocked"), ("needs_operator", "browser_required"), ("needs_operator", "blocked"),
}
ID_RE = re.compile(r"[a-f0-9]{32}\Z")
LEASE_RE = re.compile(r"[a-f0-9]{64}\Z")
TOKEN_RE = re.compile(r"[a-f0-9]{64}\Z")
FIXED_WB_URL = (
    "https://www.wildberries.ru/catalog/0/search.aspx"
    "?search=%D0%BE%D1%80%D0%B3%D0%B0%D0%BD%D0%B0%D0%B9%D0%B7%D0%B5%D1%80"
    "+%D0%B4%D0%BB%D1%8F+%D0%BA%D1%83%D1%85%D0%BD%D0%B8"
)
MAX_INPUT = 2_000_000
MAX_PROTOCOL = 16384
JOB_BUDGET_SECONDS = 40
MAX_IMPORT_FILES = 50
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class ProtocolError(ValueError):
    """Invalid broker data; do not touch local business files."""


class InputError(ValueError):
    """Invalid or missing locally staged input."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_base(raw, test_http=False):
    if not isinstance(raw, str) or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ProtocolError("invalid broker URL")
    try:
        p = urlsplit(raw)
        host = p.hostname
        port = p.port
    except ValueError:
        raise ProtocolError("invalid broker URL") from None
    if not host or p.username is not None or p.password is not None or p.query or p.fragment:
        raise ProtocolError("invalid broker URL")
    if p.path not in ("", "/", "/radar-admin/api", "/radar-admin/api/"):
        raise ProtocolError("expected /radar-admin/api")
    if p.scheme != "https":
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if not (test_http and p.scheme == "http" and loopback):
            raise ProtocolError("verified HTTPS required")
    if port == 0:
        raise ProtocolError("invalid broker port")
    return f"{p.scheme}://{p.netloc}/radar-admin/api"


def strict_json(data):
    def unique_pairs(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ProtocolError("duplicate JSON key")
            obj[key] = value
        return obj

    def invalid_constant(_):
        raise ProtocolError("nonfinite JSON value")

    try:
        return json.loads(data, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError("invalid response JSON") from None


def valid_claim(reply):
    if not isinstance(reply, dict) or set(reply) != {"job"}:
        raise ProtocolError("invalid response")
    job = reply["job"]
    if job is None:
        return None
    if not isinstance(job, dict) or set(job) != {"id", "kind", "lease"}:
        raise ProtocolError("invalid job")
    if not isinstance(job["id"], str) or not ID_RE.fullmatch(job["id"]):
        raise ProtocolError("invalid job identifier")
    if not isinstance(job["lease"], str) or not LEASE_RE.fullmatch(job["lease"]):
        raise ProtocolError("invalid job lease")
    if not isinstance(job["kind"], str) or not 1 <= len(job["kind"]) <= 64:
        raise ProtocolError("invalid job kind")
    return job


def fixed_file(path, root, *, input_file=False):
    """Reject symlinks and Windows reparse points, not only path traversal."""
    # Do not let a user-controlled junction silently change a trusted local root.
    if not path.is_relative_to(root):
        raise InputError("outside worker root")
    chain = [root]
    for part in path.relative_to(root).parts:
        chain.append(chain[-1] / part)
    for index, part in enumerate(chain):
        try:
            meta = part.lstat()
        except FileNotFoundError:
            if input_file:
                raise InputError("local input missing") from None
            raise
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & REPARSE:
            raise InputError("symbolic or reparse path refused")
        final = index == len(chain) - 1
        if final and input_file and (not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= MAX_INPUT):
            raise InputError("invalid local input size or type")
        if not final and not stat.S_ISDIR(meta.st_mode):
            raise InputError("invalid local directory")
    return path


def local_dir(path, root):
    if not fixed_file(path, root).is_dir():
        raise InputError("invalid local directory")
    return path


class Client:
    def __init__(self, base, token, test_http=False):
        self.base = api_base(base, test_http)
        if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
            raise ProtocolError("invalid token")
        self.token = token
        handlers = [HTTPSHandler(context=ssl.create_default_context()), NoRedirect()]
        if test_http and self.base.startswith("http:"):
            handlers.append(ProxyHandler({}))
        self.opener = build_opener(*handlers)

    def post(self, action, payload):
        if action not in ("claim", "finish"):
            raise ProtocolError("invalid worker operation")
        req = Request(
            self.base + "/worker/" + action, data=json.dumps(payload, allow_nan=False).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json", "Accept": "application/json",
                                    "Authorization": "Bearer " + self.token},
        )
        with self.opener.open(req, timeout=12) as res:
            data = res.read(MAX_PROTOCOL + 1)
        if len(data) > MAX_PROTOCOL:
            raise ProtocolError("oversized broker response")
        return strict_json(data) if action == "claim" else None

    def claim(self):
        return valid_claim(self.post("claim", {}))

    def finish(self, job, outcome):
        if outcome not in OUTCOMES:
            raise ProtocolError("invalid outcome")
        job = valid_claim({"job": job})
        if job is None:
            raise ProtocolError("missing lease")
        status, code = outcome
        return self.post("finish", {"id": job["id"], "lease": job["lease"], "status": status, "code": code})


class Worker:
    def __init__(self, root, *, open_attended=False, profit_radar=False):
        self.profit_radar = profit_radar
        self.root = Path(os.path.abspath(root))
        self.open_attended = open_attended

    def invoke(self, script, args, deadline, *, output=False, include_local_module=False):
        script_path = fixed_file(self.root / "Tools" / script, self.root, input_file=True)
        timeout = min(20.0, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError("local job budget exceeded")
        lead=[str(Path(sys.executable).absolute()), "-I", "-B"]
        if include_local_module:
            fixed_file(self.root / "Tools" / "profit_radar_core.py", self.root, input_file=True)
            lead += ["-c", "import pathlib,runpy,sys; sys.argv=sys.argv[1:]; sys.path.insert(0,str(pathlib.Path(sys.argv[0]).parent)); runpy.run_path(sys.argv[0],run_name='__main__')"]
        with tempfile.TemporaryFile() as out:
            run = subprocess.run(
                [*lead, str(script_path), *map(str, args)],
                shell=False, stdin=subprocess.DEVNULL, stdout=out if output else subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, cwd=self.root, timeout=timeout, check=False,
            )
            if run.returncode == 2:
                raise InputError("input rejected by local tool")
            if run.returncode:
                raise OSError("local tool failed")
            if not output:
                return None
            out.seek(0)
            data = out.read(MAX_INPUT + 1)
            if not data or len(data) > MAX_INPUT:
                raise OSError("local report exceeds limit")
            return data

    def import_observations(self, deadline):
        inbox = local_dir(self.root / "Inbox" / "Observations", self.root)
        history = local_dir(self.root / "History", self.root)
        files = sorted(inbox.glob("*.json"))
        if not files or len(files) > MAX_IMPORT_FILES:
            raise InputError("expect bounded number of staged snapshots")
        # Validate all inputs first, so a malformed file does not normally
        # cause a partially completed import. The underlying ingest is immutable.
        files = [fixed_file(f, self.root, input_file=True) for f in files]
        for file in files:
            self.invoke("radar.py", ["validate", file], deadline)
        for file in files:
            self.invoke("radar.py", ["ingest", file, "--history", history], deadline)

    def profit_batch(self, deadline):
        report_dir = local_dir(self.root / "Reports", self.root)
        staged = fixed_file(self.root / "Inbox" / "Profit" / "profit_batch.json", self.root, input_file=True)
        fx = self.root / "Data" / "cny_rub.json"
        # Always pass a fixed local path to avoid falling back to another
        # checkout's FX file. Missing FX stays missing, not an assumed rate.
        if fx.exists() or fx.is_symlink():
            fixed_file(fx, self.root, input_file=True)
        if self.profit_radar:
            result = self.invoke("profit_radar.py",[staged,"--fx",fx],deadline,output=True,include_local_module=True)
        else:
            result = self.invoke("sourcing_economics.py", ["rank", staged, "--fx", fx], deadline, output=True)
        with tempfile.NamedTemporaryFile(prefix=".profit-", dir=report_dir, delete=False) as out:
            temp = Path(out.name)
            try:
                out.write(result)
                out.flush()
                os.fsync(out.fileno())
            except BaseException:
                out.close()
                temp.unlink(missing_ok=True)
                raise
        # The unique destination comes from the local temp name, not a remote
        # job identifier. The visible JSON is written atomically.
        try:
            os.replace(temp, report_dir / (temp.name[1:] + ".json"))
        finally:
            temp.unlink(missing_ok=True)

    def attended(self, deadline):
        if not self.open_attended or os.name != "nt" or not sys.stdin.isatty() or not sys.stdout.isatty():
            return ("needs_operator", "browser_required")
        # No background thread survives a lease. An interactive operator has
        # at most the ordinary job window to permit opening the fixed URL.
        import msvcrt
        print("Open the fixed public Wildberries search? No automation will run. Type OPEN to agree.", flush=True)
        answer=[]
        while time.monotonic() < deadline:
            if not msvcrt.kbhit():
                time.sleep(0.05)
                continue
            ch=msvcrt.getwch()
            if ch in ("\r","\n"):
                if "".join(answer)=="OPEN":
                    os.startfile(FIXED_WB_URL)
                break
            if ch=="\b":
                if answer: answer.pop()
            elif len(answer)<8:
                answer.append(ch)
        return ("needs_operator", "browser_required")

    def execute(self, kind):
        if not isinstance(kind, str) or kind not in KINDS:
            return ("failed", "invalid_input")
        deadline = time.monotonic() + JOB_BUDGET_SECONDS
        try:
            if kind == "import_observations":
                self.import_observations(deadline)
            elif kind == "profit_batch":
                self.profit_batch(deadline)
            else:
                return self.attended(deadline)
        except InputError:
            return ("failed", "invalid_input")
        except (OSError, EOFError, subprocess.SubprocessError):
            return ("failed", "local_error")
        return ("succeeded", "ok")


def run_once(client, worker):
    job = client.claim()
    if job is None:
        return "empty"
    result = worker.execute(job["kind"])
    client.finish(job, result)
    return result[0]


def default_root():
    base = os.environ.get("ProgramData")
    if os.name != "nt" or not base or not Path(base).is_absolute():
        raise ProtocolError("Windows ProgramData required")
    return Path(os.path.abspath(Path(base) / "ProductRadarRunner"))


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url", required=True, help="HTTPS broker origin or /radar-admin/api URL")
    cli.add_argument("--token-file", type=Path, help="defaults to local Secrets/worker-token.txt")
    cli.add_argument("--profit-radar",action="store_true",help="select separately installed, approved Profit Radar CLI")
    cli.add_argument("--open-attended", action="store_true", help="ask a local, interactive Windows operator first")
    cli.add_argument("--test-http", action="store_true", help="loopback HTTP for tests only")
    cli.add_argument("--root", type=Path, help="temporary test root; requires --test-http")
    args = cli.parse_args(argv)
    try:
        if args.root and not args.test_http:
            raise ProtocolError("custom root only allowed in loopback test mode")
        base = api_base(args.base_url, args.test_http)
        if args.test_http and not base.startswith("http:"):
            raise ProtocolError("test mode requires explicit loopback HTTP")
        root = Path(os.path.abspath(args.root)) if args.root else default_root()
        token_path = Path(os.path.abspath(args.token_file)) if args.token_file else root / "Secrets" / "worker-token.txt"
        with fixed_file(token_path, root, input_file=True).open("rb") as token_stream:
            raw_token = token_stream.read(129)
        if len(raw_token) > 128:
            raise ProtocolError("invalid worker token length")
        token = raw_token.decode("ascii").strip()
        client = Client(base, token, args.test_http)
        outcome = run_once(client, Worker(root, open_attended=args.open_attended and not args.test_http, profit_radar=args.profit_radar))
        print("Product Radar worker:", outcome)
        return 2 if outcome == "failed" else 0
    except (ValueError, OSError, URLError):
        # Do not echo token, URLs, paths, response bodies, or subprocess logs.
        print("Product Radar worker: broker or local configuration unavailable", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
