#!/usr/bin/env python3
"""Loopback-only Product Radar task broker. No job execution on this host."""
from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
from threading import Lock
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

ADMIN_PATH = "/radar-admin/"
API = ADMIN_PATH + "api"
JOB_KINDS = frozenset({"import_observations", "profit_batch", "collect_wb_attended"})
OUTCOMES = {
    "succeeded": frozenset({"ok"}),
    "failed": frozenset({"invalid_input", "local_error", "blocked"}),
    "needs_operator": frozenset({"browser_required", "blocked"}),
}
ID = re.compile(r"[a-f0-9]{32}\Z")
TOKEN = re.compile(r"[a-f0-9]{64}\Z")
SESSION_COOKIE = "radar_operator"
SESSION_TTL = 3600
LEASE_TTL = 900
MAX_QUEUED = 10
MAX_BODY = 4096
MAX_SESSIONS = 32


class Problem(Exception):
    def __init__(self,status,code):
        super().__init__(code)
        self.status=status
        self.code=code


def fail(status,code):
    raise Problem(status,code)


def dig(value):
    return sha256(value.encode("ascii")).hexdigest()


def strict_keys(obj, names):
    if not isinstance(obj,dict) or set(obj)!=set(names):
        fail(400,"invalid_fields")
    return obj


def check_state(path):
    if path.is_symlink() or not path.is_dir() or stat.S_IMODE(path.stat().st_mode)&0o077:
        raise ValueError("state must be a private directory (0700), outside the website root")
    if os.name!="nt" and path.stat().st_uid!=os.geteuid():
        raise ValueError("state must be owned by the service account")


def init_state(path):
    old_umask=os.umask(0o077)
    try:
        # Refuse an existing path; don't rotate credentials on a repeated command.
        path.mkdir(mode=0o700)
        for name in ("operator-key.txt","worker-token.txt"):
            with (path/name).open("x",encoding="ascii") as file:
                file.write(secrets.token_hex(32)+"\n")
    finally:
        os.umask(old_umask)


def secure_value(state,name):
    f=state/name
    if f.is_symlink() or not f.is_file() or stat.S_IMODE(f.stat().st_mode)&0o077:
        raise ValueError("credential file must be regular and private (0600)")
    v=f.read_text(encoding="ascii").strip()
    if not TOKEN.fullmatch(v):
        raise ValueError("invalid credential file format")
    return v


class Queue:
    def __init__(self,path,clock=time):
        self.path=path
        self.now=clock
        flags=os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd=os.open(path,flags,0o600)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode)&0o077:
                raise ValueError("existing job database must be a regular private file")
        else:
            os.close(fd)
        with self.db() as d:
            d.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, code TEXT,
                requested INTEGER NOT NULL, updated INTEGER NOT NULL, lease_hash TEXT, expires INTEGER
            );
            CREATE TABLE IF NOT EXISTS worker (id INTEGER PRIMARY KEY CHECK(id=1), seen INTEGER NOT NULL);
            """)

    @contextmanager
    def db(self):
        d=sqlite3.connect(self.path,timeout=5,isolation_level=None)
        d.row_factory=sqlite3.Row
        try:
            d.execute("BEGIN IMMEDIATE")
            yield d
            d.commit()
        except BaseException:
            d.rollback()
            raise
        finally:
            d.close()

    def expire(self,d,t):
        d.execute("UPDATE jobs SET state='failed',code='lease_expired',updated=?,lease_hash=NULL,expires=NULL WHERE state='running' AND expires<=?",(t,t))

    def enqueue(self,kind):
        if not isinstance(kind,str) or kind not in JOB_KINDS:
            fail(400,"unknown_job")
        now=int(self.now())
        with self.db() as d:
            self.expire(d,now)
            if d.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]>=MAX_QUEUED:
                fail(409,"queue_full")
            if d.execute("SELECT 1 FROM jobs WHERE kind=? AND state IN ('queued','running')",(kind,)).fetchone():
                fail(409,"already_pending")
            ident=uuid4().hex
            d.execute("INSERT INTO jobs(id,kind,state,requested,updated) VALUES(?,?,'queued',?,?)",(ident,kind,now,now))
        return {"id":ident,"kind":kind,"state":"queued"}

    def claim(self):
        now=int(self.now())
        with self.db() as d:
            self.expire(d,now)
            d.execute("INSERT INTO worker VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen",(now,))
            # Dedicated worker runs only one operation at a time.
            if d.execute("SELECT 1 FROM jobs WHERE state='running'").fetchone():
                return None
            row=d.execute("SELECT id,kind FROM jobs WHERE state='queued' ORDER BY requested,id LIMIT 1").fetchone()
            if not row:
                return None
            lease=secrets.token_hex(32)
            d.execute("UPDATE jobs SET state='running',updated=?,lease_hash=?,expires=? WHERE id=?",(now,dig(lease),now+LEASE_TTL,row["id"]))
            return {"id":row["id"],"kind":row["kind"],"lease":lease}

    def finish(self,ident,lease,status,code):
        if not isinstance(ident,str) or not ID.fullmatch(ident) or not isinstance(lease,str) or not TOKEN.fullmatch(lease):
            fail(400,"invalid_lease")
        if not isinstance(status,str) or status not in OUTCOMES or not isinstance(code,str) or code not in OUTCOMES[status]:
            fail(400,"invalid_outcome")
        now=int(self.now())
        with self.db() as d:
            self.expire(d,now)
            row=d.execute("SELECT state,lease_hash FROM jobs WHERE id=?",(ident,)).fetchone()
            valid=bool(row and row["state"]=="running" and row["lease_hash"] and secrets.compare_digest(row["lease_hash"],dig(lease)))
            if valid:
                d.execute("UPDATE jobs SET state=?,code=?,updated=?,lease_hash=NULL,expires=NULL WHERE id=?",(status,code,now,ident))
                d.execute("INSERT INTO worker VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen",(now,))
        if not valid:
            fail(409,"claim_not_active")
        return {"id":ident,"state":status}

    def cancel(self,ident):
        if not isinstance(ident,str) or not ID.fullmatch(ident):
            fail(400,"invalid_job_id")
        with self.db() as d:
            row=d.execute("UPDATE jobs SET state='cancelled',code='cancelled_by_operator',updated=? WHERE id=? AND state='queued'",(int(self.now()),ident))
            if row.rowcount!=1:
                fail(409,"job_not_queued")
        return {"id":ident,"state":"cancelled"}

    def status(self):
        with self.db() as d:
            self.expire(d,int(self.now()))
            jobs=[dict(r) for r in d.execute("SELECT id,kind,state,code,requested,updated FROM jobs ORDER BY requested DESC,rowid DESC LIMIT 40")]
            last=d.execute("SELECT seen FROM worker WHERE id=1").fetchone()
        return {"jobs":jobs,"worker_last_seen":last[0] if last else None}


class Access:
    def __init__(self,operator,worker,origin,clock=time):
        if operator==worker:
            raise ValueError("operator and worker credentials must be distinct")
        self.operator=operator
        self.worker=worker
        self.origin=origin
        self.clock=clock
        self.sessions={}
        self.failed=[]
        self.lock=Lock()

    def login(self,key):
        with self.lock:
            now=self.clock()
            self.failed=[t for t in self.failed if t>now-60]
            if len(self.failed)>=10:
                fail(429,"login_rate_limited")
            if not isinstance(key,str) or not TOKEN.fullmatch(key) or not secrets.compare_digest(key,self.operator):
                self.failed.append(now)
                fail(401,"not_authorized")
            self.sessions={k:v for k,v in self.sessions.items() if v[1]>now}
            if len(self.sessions)>=MAX_SESSIONS:
                self.sessions.pop(next(iter(self.sessions)))
            session=secrets.token_hex(32)
            csrf=secrets.token_hex(32)
            self.sessions[dig(session)]=(csrf,now+SESSION_TTL)
            return session,csrf

    def session(self,raw_cookie):
        c=SimpleCookie()
        try:
            c.load(raw_cookie or "")
        except Exception:
            return None,None
        raw=c[SESSION_COOKIE].value if SESSION_COOKIE in c else None
        if not raw or not TOKEN.fullmatch(raw):
            return None,None
        key=dig(raw)
        with self.lock:
            entry=self.sessions.get(key)
            return (key,entry[0]) if entry and entry[1]>self.clock() else (None,None)

    def logout(self,key):
        with self.lock:
            self.sessions.pop(key,None)


class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=16
    def __init__(self,address,queue,access,assets):
        self.queue=queue
        self.access=access
        self.assets=assets
        super().__init__(address,Handler)

    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(8)
        return sock,addr


class Handler(BaseHTTPRequestHandler):
    server_version="RadarControl"
    sys_version=""
    def log_message(self,*args):
        pass # Never log credentials, bodies, job leases, paths or query strings.

    def reply(self,status,data,mime="application/json; charset=utf-8",cookie=None):
        body=(json.dumps(data,ensure_ascii=False,separators=(",",":"))+"\n").encode() if not isinstance(data,bytes) else data
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if cookie:
            self.send_header("Set-Cookie",cookie)
        self.end_headers()
        if self.command!="HEAD":
            self.wfile.write(body)

    def guarded(self,operation):
        try:
            if self.headers.get("Host") != urlsplit(self.server.access.origin).netloc:
                fail(400,"host_denied")
            operation()
        except Problem as ex:
            self.reply(ex.status,{"error":ex.code})
        except (BrokenPipeError,ConnectionResetError):
            return
        except (OSError,ValueError,sqlite3.Error):
            self.reply(503,{"error":"service_unavailable"})

    def do_GET(self):
        self.guarded(self.get)

    def get(self):
        files={ADMIN_PATH:("radar_admin.html","text/html"), ADMIN_PATH+"admin.js":("radar_admin.js","text/javascript"), ADMIN_PATH+"admin.css":("radar_admin.css","text/css")}
        if self.path in files:
            name,mime=files[self.path]
            return self.reply(200,(self.server.assets/name).read_bytes(),mime+"; charset=utf-8")
        if self.path==API+"/status":
            _,csrf=self.admin()
            return self.reply(200,{**self.server.queue.status(),"csrf":csrf})
        fail(404,"not_found")

    def read_json(self):
        c=self.headers.get("Content-Length","")
        if not c.isascii() or not c.isdigit() or len(c)>5 or not 1<=int(c)<=MAX_BODY:
            fail(413,"request_size")
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"):
            fail(415,"invalid_content_type")
        def pairs(xs):
            d={}
            for key,v in xs:
                if key in d: fail(400,"invalid_json")
                d[key]=v
            return d
        try:
            return json.loads(self.rfile.read(int(c)),object_pairs_hook=pairs,parse_constant=lambda _:fail(400,"invalid_json"))
        except (ValueError,RecursionError):
            fail(400,"invalid_json")

    def cookie(self,value,ttl=SESSION_TTL):
        secure="; Secure" if self.server.access.origin.startswith("https://") else ""
        return f"{SESSION_COOKIE}={value}; Path={ADMIN_PATH}; Max-Age={ttl}; HttpOnly; SameSite=Strict"+secure

    def origin(self):
        if self.headers.get("Origin") != self.server.access.origin:
            fail(403,"origin_denied")

    def admin(self,modify=False):
        key,csrf=self.server.access.session(self.headers.get("Cookie"))
        if not key:
            fail(401,"not_authorized")
        if modify:
            self.origin()
            nonce=self.headers.get("X-CSRF-Token") or ""
            if not TOKEN.fullmatch(nonce) or not secrets.compare_digest(nonce,csrf):
                fail(403,"csrf_denied")
        return key,csrf

    def worker(self):
        raw=self.headers.get("Authorization","").removeprefix("Bearer ")
        if not TOKEN.fullmatch(raw) or self.headers.get("Authorization","")!="Bearer "+raw or not secrets.compare_digest(raw,self.server.access.worker):
            fail(401,"not_authorized")

    def do_POST(self):
        self.guarded(self.post)

    def post(self):
        path=self.path
        access=self.server.access
        q=self.server.queue
        if path==API+"/login":
            self.origin()
            body=strict_keys(self.read_json(),{"key"})
            session,csrf=access.login(body["key"])
            return self.reply(200,{"csrf":csrf},cookie=self.cookie(session))
        if path in {API+"/jobs",API+"/cancel",API+"/logout"}:
            key,_=self.admin(modify=True)
            data=self.read_json()
            if path==API+"/jobs":
                return self.reply(201,q.enqueue(strict_keys(data,{"kind"})["kind"]))
            if path==API+"/cancel":
                return self.reply(200,q.cancel(strict_keys(data,{"id"})["id"]))
            strict_keys(data,set())
            access.logout(key)
            return self.reply(200,{"ok":True},cookie=self.cookie("",0))
        if path in {API+"/worker/claim",API+"/worker/finish"}:
            self.worker()
            data=self.read_json()
            if path.endswith("/claim"):
                strict_keys(data,set())
                return self.reply(200,{"job":q.claim()})
            strict_keys(data,{"id","lease","status","code"})
            return self.reply(200,q.finish(data["id"],data["lease"],data["status"],data["code"]))
        fail(404,"not_found")


def check_origin(origin,test_http):
    u=urlsplit(origin)
    if not u.hostname or u.username or u.password or u.path or u.query or u.fragment or origin!=f"{u.scheme}://{u.netloc}":
        raise ValueError("origin must be an exact scheme and authority (no path)")
    if test_http and u.scheme=="http" and u.hostname=="127.0.0.1":
        return origin
    try:
        private_address=ipaddress.ip_address(u.hostname).is_private
    except ValueError:
        private_address=False
    private_name=u.hostname.endswith((".home.arpa",".internal",".lan"))
    if u.scheme!="https" or not (private_address or private_name):
        raise ValueError("operator origin must be a separate private HTTPS address, never the public website origin")
    return origin


def main():
    parser=ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest="action",required=True)
    for name in ("init","serve"):
        p=subs.add_parser(name);p.add_argument("--state",required=True,type=Path)
        p.add_argument("--public-root",required=True,type=Path,help="Existing website document root, used only to reject overlapping state")
        if name=="serve":
            p.add_argument("--origin",required=True);p.add_argument("--port",default=9346,type=int)
            p.add_argument("--test-http",action="store_true")
    args=parser.parse_args()
    os.umask(0o077)
    try:
        private=args.state.resolve()
        public=args.public_root.resolve(strict=True)
        if not public.is_dir() or private.is_relative_to(public) or public.is_relative_to(private):
            raise ValueError("private state must not overlap the public root")
        if args.action=="init":
            init_state(args.state)
            print("Created private operator and worker credential files; nothing was printed or published.")
            return 0
        check_state(args.state)
        origin=check_origin(args.origin,args.test_http)
        operator=secure_value(args.state,"operator-key.txt")
        worker=secure_value(args.state,"worker-token.txt")
        with Server(("127.0.0.1",args.port),Queue(args.state/"queue.sqlite3"),Access(operator,worker,origin),Path(__file__).parent) as server:
            print("Radar Control listening on 127.0.0.1; no browser tasks run here.",flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (ValueError,OSError) as exc:
        # Do not log state filenames or contents.
        print("Radar Control: local configuration or socket unavailable.")
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
