from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from ops import radar_control as rc

ROOT=Path(__file__).resolve().parents[1]
OP="a"*64
WORK="b"*64
ORIGIN="https://radar.home.arpa"


@unittest.skipUnless(os.name == "posix", "Orange Pi broker uses Linux file-permission semantics")
class ControlTests(unittest.TestCase):
    def setUp(self):
        def utc(): return self.now
        self.now=2000000000
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state=Path(self.temp.name)
        self.q=rc.Queue(self.state/"queue.sqlite3",utc)
        self.access=rc.Access(OP,WORK,ORIGIN,utc)
        self.server=rc.Server(("127.0.0.1",0),self.q,self.access,ROOT/"ops")
        self.addCleanup(self.server.server_close)
        self.thread=Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)

    def call(self,path,body=None,headers=None,raw=None):
        h={"Host":"radar.home.arpa",**(headers or {})}
        method="GET" if body is None and raw is None else "POST"
        if method=="POST":
            h.setdefault("Content-Type","application/json")
        c=HTTPConnection("127.0.0.1",self.server.server_port,timeout=4)
        try:
            c.request(method,path,raw if raw is not None else json.dumps(body) if body is not None else None,h)
            response=c.getresponse()
            raw=response.read()
            return response.status,response.headers, json.loads(raw) if response.headers.get_content_type()=="application/json" else raw
        finally:
            c.close()

    def login(self):
        s,h,d=self.call(rc.API+"/login",{"key":OP},{"Origin":ORIGIN})
        self.assertEqual(s,200)
        cookie=h["Set-Cookie"]
        self.assertIn("HttpOnly",cookie)
        self.assertIn("SameSite=Strict",cookie)
        self.assertIn("Secure",cookie)
        self.assertNotIn(OP,cookie)
        return {"Cookie":cookie.split(";",1)[0],"Origin":ORIGIN,"X-CSRF-Token":d["csrf"]}

    def test_browser_and_worker_roles_and_secret_redaction(self):
        self.assertEqual(self.call(rc.API+"/status")[0],401)
        self.assertEqual(self.call(rc.API+"/worker/claim",{},{"Authorization":"Bearer "+OP})[0],401)
        self.assertEqual(self.call(rc.API+"/status",headers={"Authorization":"Bearer "+WORK})[0],401)
        s,h,page=self.call(rc.ADMIN_PATH)
        self.assertEqual(s,200)
        self.assertIn(b"id=\"login\"",page)
        self.assertIn("frame-ancestors 'none'",h["Content-Security-Policy"])
        self.assertEqual(h["Cache-Control"],"no-store")
        self.assertNotIn(OP.encode(),page)
        self.assertNotIn(WORK.encode(),page)

    def test_reject_cross_site_bad_host_csrf_and_arbitrary_work(self):
        self.assertEqual(self.call(rc.API+"/login",{"key":OP},{"Origin":"https://another.example"})[0],403)
        self.assertEqual(self.call(rc.API+"/status",headers={"Host":"different.example"})[0],400)
        admin=self.login()
        self.assertEqual(self.call(rc.API+"/jobs",{"kind":"import_observations"},{**admin,"X-CSRF-Token":"0"*64})[0],403)
        self.assertEqual(self.call(rc.API+"/jobs",{"kind":"import_observations"},{**admin,"Origin":"null"})[0],403)
        self.assertEqual(self.call(rc.API+"/jobs",{"kind":"shell"},admin)[0],400)
        self.assertEqual(self.call(rc.API+"/jobs",{"kind":"collect_wb_attended","url":"https://example.com"},admin)[0],400)
        self.assertEqual(self.call(rc.API+"/jobs",headers=admin,raw='{"kind":"profit_batch","kind":"profit_batch"}')[0],400)
        self.assertEqual(self.call(rc.API+"/status",headers=admin)[2]["jobs"],[])

    def test_real_http_complete_cancel_and_no_lease_exposure(self):
        admin=self.login()
        worker={"Authorization":"Bearer "+WORK}
        self.assertEqual(self.call(rc.API+"/worker/claim",{},worker)[2]["job"],None)
        s,_,d=self.call(rc.API+"/jobs",{"kind":"import_observations"},admin)
        self.assertEqual(s,201)
        ident=d["id"]
        self.assertEqual(self.call(rc.API+"/jobs",{"kind":"import_observations"},admin)[0],409)
        job=self.call(rc.API+"/worker/claim",{},worker)[2]["job"]
        self.assertEqual(job["id"],ident)
        self.assertEqual(job["kind"],"import_observations")
        self.assertEqual(self.call(rc.API+"/worker/claim",{},worker)[2]["job"],None)
        self.assertEqual(self.call(rc.API+"/cancel",{"id":ident},admin)[0],409)
        finish={k:job[k] for k in ("id","lease")}|{"status":"succeeded","code":"ok"}
        self.assertEqual(self.call(rc.API+"/worker/finish",{**finish,"lease":"e"*64},worker)[0],409)
        self.assertEqual(self.call(rc.API+"/worker/finish",{**finish,"message":"arbitrary payload"},worker)[0],400)
        self.assertEqual(self.call(rc.API+"/worker/finish",finish,worker)[0],200)
        self.assertEqual(self.call(rc.API+"/worker/finish",finish,worker)[0],409)
        status=self.call(rc.API+"/status",headers=admin)[2]
        self.assertEqual(status["jobs"][0]["state"],"succeeded")
        self.assertNotIn(job["lease"],json.dumps(status))
        self.assertEqual(status["worker_last_seen"],self.now)
        new=self.call(rc.API+"/jobs",{"kind":"collect_wb_attended"},admin)[2]["id"]
        self.assertEqual(self.call(rc.API+"/cancel",{"id":new},admin)[2]["state"],"cancelled")

    def test_lease_expiry_never_auto_retries_and_persists(self):
        job=self.q.enqueue("collect_wb_attended")
        claim=self.q.claim()
        self.now += rc.LEASE_TTL
        with self.assertRaisesRegex(rc.Problem,"claim_not_active"):
            self.q.finish(claim["id"],claim["lease"],"needs_operator","browser_required")
        q2=rc.Queue(self.state/"queue.sqlite3",lambda:self.now)
        self.assertIsNone(q2.claim())
        row=q2.status()["jobs"][0]
        self.assertEqual(row["id"],job["id"])
        self.assertEqual((row["state"],row["code"]),("failed","lease_expired"))

    def test_simultaneous_claim_returns_one_job(self):
        self.q.enqueue("import_observations")
        self.q.enqueue("profit_batch")
        with ThreadPoolExecutor(max_workers=4) as t:
            out=list(t.map(lambda _:self.q.claim(),range(4)))
        self.assertEqual(sum(r is not None for r in out),1)

    def test_logout_expiry_and_login_throttle(self):
        admin=self.login()
        self.assertEqual(self.call(rc.API+"/logout",{},admin)[0],200)
        self.assertEqual(self.call(rc.API+"/status",headers=admin)[0],401)
        admin=self.login()
        self.now += rc.SESSION_TTL + 1
        self.assertEqual(self.call(rc.API+"/status",headers=admin)[0],401)
        for _ in range(10):
            self.assertEqual(self.call(rc.API+"/login",{"key":"invalid"},{"Origin":ORIGIN})[0],401)
        self.assertEqual(self.call(rc.API+"/login",{"key":OP},{"Origin":ORIGIN})[0],429)

    def test_private_origin_and_public_service_worker_separation(self):
        for origin in ("https://radar.hugedune.ru","https://radar.hugedune.ru:9443","https://example.com","http://10.77.0.2:9346"):
            with self.assertRaises(ValueError):
                rc.check_origin(origin,False)
        self.assertEqual(rc.check_origin("https://radar.home.arpa",False),"https://radar.home.arpa")
        self.assertEqual(rc.check_origin("http://127.0.0.1:9346",True),"http://127.0.0.1:9346")

    def test_state_keys_are_distinct_and_not_overwritten(self):
        state=self.state/"init"
        rc.init_state(state);rc.check_state(state)
        a=rc.secure_value(state,"operator-key.txt")
        b=rc.secure_value(state,"worker-token.txt")
        self.assertNotEqual(a,b)
        with self.assertRaises(FileExistsError): rc.init_state(state)
        self.assertEqual(rc.secure_value(state,"operator-key.txt"),a)

if __name__=="__main__":
    unittest.main()
