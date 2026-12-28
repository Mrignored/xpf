"""End-to-end tests: real xui-factor binary + real SQLite database + real HTTP server.

Run with:  XFP_TEST_BIN=/path/to/xui-factor python3 -m unittest discover -s tests -v
"""
import gzip
import http.client
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

TMP = tempfile.mkdtemp(prefix="xfp-test-")
DB = os.path.join(TMP, "x-ui.db")
FACTOR_CFG = os.path.join(TMP, "config.json")
PANEL_CFG = os.path.join(TMP, "panel.json")
os.environ.update({
    "XFP_CONFIG": PANEL_CFG,
    "XFP_FACTOR_CONFIG": FACTOR_CFG,
    "XFP_FACTOR_BIN": os.environ.get("XFP_TEST_BIN", "/tmp/xui-factor-bin"),
    "XFP_FACTOR_UNIT": os.path.join(TMP, "xui-factor.service"),
    "XFP_BACKUP_DIR": os.path.join(TMP, "factor-backups"),
})

from xfpanel import auth, core, server, settings  # noqa: E402


def build_db():
    if os.path.exists(DB):
        os.remove(DB)
    c = sqlite3.connect(DB)
    c.executescript("""
    create table inbounds(id integer primary key autoincrement,user_id int,up int,down int,total int,remark text,enable int,expiry_time int,port int,protocol text,tag text unique,settings text);
    create table client_traffics(id integer primary key autoincrement,inbound_id int,enable int,email text unique,up int,down int,expiry_time int,total int,reset int default 0,reset_day int default 0,reset_weekday int default 0,reset_max int default 0,reset_count int default 0,last_online int default 0,last_sub_fetch int default 0);
    create table clients(id integer primary key autoincrement,email text unique not null,sub_id text,enable int default 1);
    create table client_inbounds(client_id int,inbound_id int,flow_override text,created_at int,primary key(client_id,inbound_id));
    create table settings(id integer primary key,key text,value text);
    insert into inbounds(id,remark,enable,port,protocol,tag) values(1,'vless-443',1,443,'vless','a'),(2,'trojan_8443',1,8443,'trojan','b'),(3,'empty',1,1,'vmess','c');
    """)
    for i in range(1, 8):
        inbound = 1 if i <= 3 else 2
        c.execute("insert into client_traffics(inbound_id,enable,email,up,down,total) values(?,?,?,?,?,0)", (inbound, 1, "user%d" % i, 1000, 2000))
        c.execute("insert into clients(email) values(?)", ("user%d" % i,))
        c.execute("insert into client_inbounds values(?,?,?,?)", (i, inbound, "", 0))
    c.commit()
    c.close()
    with open(FACTOR_CFG, "w") as fh:
        json.dump({"database_backend": "sqlite", "database_path": DB, "poll_interval": "5s", "busy_timeout": "5s",
                   "backup_dir": os.path.join(TMP, "bk"), "enable_backups": False, "log_level": "info",
                   "auto_cleanup": True, "missing_client_grace": "30s", "disabled_rule_retention": "7d",
                   "audit_retention": "30d"}, fh)


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, None

    def call(self, method, path, body=None, headers=None, csrf=True, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        hdrs = dict(headers or {})
        if csrf and method == "POST":
            hdrs["X-Requested-With"] = "XFPanel"
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        payload = None
        if raw is not None:
            payload = raw
            hdrs["Content-Type"] = "application/octet-stream"
        elif body is not None:
            payload = json.dumps(body)
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, payload, hdrs)
        resp = conn.getresponse()
        data = resp.read()
        set_cookie = resp.getheader("Set-Cookie")
        if set_cookie and method == "POST" and path == "/api/login" and resp.status == 200:
            self.cookie = set_cookie.split(";")[0]
        conn.close()
        if resp.getheader("Content-Disposition"):
            return resp.status, data, resp
        try:
            return resp.status, json.loads(data) if data else None, resp
        except ValueError:
            return resp.status, data, resp

    def get(self, path):
        return self.call("GET", path)[:2]

    def post(self, path, body=None):
        return self.call("POST", path, body or {})[:2]


class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings.save_panel_config(settings.ensure_secret({**settings.DEFAULTS, "username": "admin",
                                                           "password_hash": auth.hash_password("secret-pass-1")}))
        core.Manager.service_status = lambda self: {"active": "unknown", "enabled": "unknown", "installed": False}
        core.Manager._systemctl = staticmethod(lambda *a, **k: core.Result(127, "", "systemctl not available"))
        cls.mgr = core.Manager()
        cfg = settings.load_panel_config()
        # Reserve a free high port on loopback. PanelServer treats port 0 as unset,
        # so passing zero would fall back to the real default port (909), which
        # non-root GitHub Actions runners cannot bind.
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            cfg["port"] = probe.getsockname()[1]
        cfg["host"] = "127.0.0.1"
        cls.srv = server.PanelServer(cfg, server.ConfigCache(PANEL_CFG), cls.mgr)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        build_db()
        self.mgr.reader.invalidate()
        shutil.rmtree(os.environ["XFP_BACKUP_DIR"], ignore_errors=True)  # every test starts with no backups
        self.c = Client(self.port)
        status, _ = self.c.post("/api/login", {"username": "admin", "password": "secret-pass-1"})
        self.assertEqual(status, 200)

    # ---------------------------------------------------------- auth
    def test_requires_login_and_csrf(self):
        anon = Client(self.port)
        self.assertEqual(anon.get("/api/overview")[0], 401)
        self.assertEqual(anon.post("/api/login", {"username": "admin", "password": "bad"})[0], 401)
        status, _, _ = self.c.call("POST", "/api/actions/doctor", {}, csrf=False)
        self.assertEqual(status, 403)
        status, _, _ = self.c.call("POST", "/api/actions/doctor", {}, headers={"X-Requested-With": "XFPanel", "Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.c.get("/api/me")[0], 200)

    def test_static_files_and_headers(self):
        status, body, resp = self.c.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("default-src 'self'", resp.getheader("Content-Security-Policy"))
        self.assertEqual(self.c.call("GET", "/../etc/passwd")[0], 404)
        self.assertEqual(self.c.call("GET", "/app.js")[0], 200)

    def test_login_throttle(self):
        anon = Client(self.port)
        statuses = [anon.post("/api/login", {"username": "admin", "password": "x%d" % i})[0] for i in range(7)]
        self.assertEqual(statuses[-1], 429)
        self.srv.throttle = auth.LoginThrottle()

    # ---------------------------------------------------------- factors
    def test_overview_without_tables(self):
        _, data = self.c.get("/api/overview")
        self.assertFalse(data["tables"])
        self.assertEqual(data["clients_total"], 7)

    def test_dashboard_overview_defers_traffic_impact(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        original = self.mgr.reader._impact
        self.mgr.reader._impact = lambda conn: (_ for _ in ()).throw(AssertionError("impact must be deferred"))
        try:
            status, data = self.c.get("/api/overview")
            self.assertEqual(status, 200)
            self.assertTrue(data["impact_pending"])
            self.assertEqual(data["factored_clients"], 1)
        finally:
            self.mgr.reader._impact = original
        # The separate endpoint still calculates the complete audit metric.
        status, impact = self.c.get("/api/overview/impact")
        self.assertEqual(status, 200)
        self.assertEqual(impact["applications"], 0)

    def test_validation(self):
        for bad in ("0.5", "abc", "", "1.1234567", "-2", "99999999"):
            status, data = self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": bad})
            self.assertEqual(status, 400, bad)
        status, data = self.c.post("/api/clients/set", {"items": [], "factor": "2"})
        self.assertEqual(status, 400)

    def test_client_lifecycle(self):
        status, data = self.c.post("/api/clients/set", {"items": [{"email": "user1", "inbound_id": 1}], "factor": "1.5"})
        self.assertEqual((status, data["ok"], data["failed"]), (200, 1, []))
        _, lst = self.c.get("/api/clients?state=factored")
        self.assertEqual([(i["email"], i["factor"], i["source"]) for i in lst["items"]], [("user1", "1.5", "global_client")])
        # setting it again replaces the factor
        self.c.post("/api/clients/set", {"items": [{"email": "user1", "inbound_id": 1}], "factor": "3"})
        _, lst = self.c.get("/api/clients?q=user1")
        self.assertEqual((lst["items"][0]["factor"], lst["items"][0]["source"]), ("3", "global_client"))
        # remove drops the client factor
        status, data = self.c.post("/api/clients/remove", {"items": [{"email": "user1", "inbound_id": 1}]})
        self.assertEqual(data["ok"], 1)
        _, lst = self.c.get("/api/clients?state=factored")
        self.assertEqual(lst["total"], 0)
        # removing again reports a per-item failure instead of crashing
        status, data = self.c.post("/api/clients/remove", {"items": [{"email": "user1", "inbound_id": 1}]})
        self.assertEqual((status, data["ok"], len(data["failed"])), (200, 0, 1))

    def test_unknown_client_and_inbound(self):
        _, data = self.c.post("/api/clients/set", {"items": [{"email": "ghost"}], "factor": "2"})
        self.assertEqual(data["ok"], 0)
        self.assertIn("پیدا نشد", data["failed"][0]["error"])
        _, data = self.c.post("/api/inbounds/set", {"ids": [99], "factor": "2"})
        self.assertEqual(data["ok"], 0)

    def test_global_client_factor_overrides_inbound_scope_and_falls_back_when_removed(self):
        # user1 is covered by inbound 1, but a global email rule must win over
        # that scope and any previously-created per-inbound override.
        status, data = self.c.post("/api/inbounds/set", {"ids": [1], "factor": "1.5"})
        self.assertEqual((status, data["ok"]), (200, 1))
        self.mgr.cli_strict("override", "--email", "user1", "--inbound-id", "1", "--factor", "3")  # left by an older panel
        self.assertEqual(self.mgr.reader.client_state("user1", 1)["override"], True)

        status, data = self.c.post("/api/clients/set", {"items": [{"email": "user1", "global": True}], "factor": "2"})
        self.assertEqual((status, data["ok"], data["failed"]), (200, 1, []), data)
        state = self.mgr.reader.client_state("user1", 1)
        self.assertTrue(state["global_rule"])
        self.assertFalse(state["override"])
        self.assertIsNotNone(self.mgr.reader.live_inbound_scope(1))  # inbound fallback remains intact
        decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
        self.assertTrue(decision.ok, decision.err)
        self.assertIn("2", decision.out)

        _, clients = self.c.get("/api/clients?q=user1")
        item = clients["items"][0]
        self.assertEqual((item["source"], item["factor"], item["global_client"]), ("global_client", "2", True))
        _, filtered = self.c.get("/api/clients?inbound_id=1&q=user1")
        self.assertEqual((filtered["items"][0]["source"], filtered["items"][0]["factor"]), ("global_client", "2"))

        status, data = self.c.post("/api/clients/remove", {"items": [{"email": "user1", "global": True}]})
        self.assertEqual((status, data["ok"], data["failed"]), (200, 1, []), data)
        self.assertFalse(self.mgr.reader.client_state("user1", 1)["global_rule"])
        _, clients = self.c.get("/api/clients?q=user1")
        self.assertEqual((clients["items"][0]["source"], clients["items"][0]["factor"]), ("scope", "1.5"))

    def _decision(self, email, inbound_id):
        res = self.mgr.cli("explain", "--email", email, "--inbound-id", str(inbound_id))
        self.assertTrue(res.ok, res.err)
        return res.out

    def test_client_factor_wins_in_either_order_and_factor_one_exempts(self):
        self.mgr.set_client("user1", None, "3")       # before the inbound factor
        self.mgr.set_inbound(1, "1.5")
        self.mgr.set_client("user2", None, "1")       # after it; 1 means "not multiplied"
        self.assertIn("effective factor: 3", self._decision("user1", 1))
        self.assertIn("effective factor: 1\n", self._decision("user2", 1) + "\n")
        self.assertIn("effective factor: 1.5", self._decision("user3", 1))
        self.mgr.remove_inbound(1)
        self.mgr.set_inbound(1, "1.2")                # inbound changes never touch it
        self.assertIn("effective factor: 3", self._decision("user1", 1))

    def test_every_client_of_an_inbound_can_have_its_own_factor(self):
        for mail in ("user1", "user2", "user3"):
            self.mgr.set_client(mail, None, "2")
        result = self.mgr.set_inbound(1, "1.5")
        self.assertEqual(result["factor"], "1.5")
        self.assertEqual(self.mgr.reader.live_inbound_scope(1)["factor"], "1.5")
        self.assertIn("effective factor: 2", self._decision("user1", 1))

    def test_override_of_an_older_panel_is_shown_on_every_inbound(self):
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds VALUES(1, 2, '', 0)")
        conn.commit(); conn.close()
        self.mgr.set_inbound(1, "1.5")
        self.mgr.set_inbound(2, "1.5")
        self.mgr.cli_strict("override", "--email", "user1", "--inbound-id", "1", "--factor", "3")
        self.mgr.reader.invalidate()
        for query in ("q=user1", "q=user1&inbound_id=2"):
            _, lst = self.c.get("/api/clients?" + query)
            self.assertEqual((lst["items"][0]["source"], lst["items"][0]["factor"]), ("override", "3"), query)
        self.assertEqual(self.mgr.remove_client("user1", 2)["removed"], ["override"])
        self.assertIn("effective factor: 1.5", self._decision("user1", 1))

    def test_saving_an_inbound_turns_old_client_rules_into_client_factors(self):
        self.mgr.set_inbound(1, "1.5")
        self.mgr.cli_strict("enable", "--email", "user4", "--inbound-id", "2", "--factor", "3")
        result = self.mgr.set_inbound(2, "1.2")
        self.assertEqual((result["restored_client_rules"], result["warnings"]), (1, []))
        result = self.mgr.set_inbound(2, "1.4")       # nothing left to convert
        self.assertEqual((result["restored_client_rules"], result["warnings"]), (0, []))
        self.assertEqual(self.mgr.reader.client_global_rule("user4")["factor"], "3")
        self.assertIn("effective factor: 3", self._decision("user4", 2))

    def test_old_client_rule_on_an_unfactored_inbound_becomes_the_client_factor(self):
        self.mgr.cli_strict("enable", "--email", "user4", "--inbound-id", "2", "--factor", "1.5")
        self.mgr.cli_strict("override", "--email", "user4", "--inbound-id", "2", "--factor", "3")
        result = self.mgr.set_inbound(2, "1.4")
        self.assertEqual((result["restored_client_rules"], len(result["warnings"])), (1, 1))
        self.assertEqual(self.mgr.reader.client_global_rule("user4")["factor"], "3")
        _, ib = self.c.get("/api/inbounds")
        self.assertEqual({i["id"]: i["client_rules"] for i in ib["items"]}[2], 1)

    def test_own_factor_clients_do_not_block_inbound_factors(self):
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds VALUES(1, 2, '', 0)")
        conn.commit(); conn.close()
        self.mgr.set_inbound(1, "1.5")
        with self.assertRaises(core.FactorError):
            self.mgr.set_inbound(2, "2")             # skip policy: ambiguous for user1
        self.mgr.set_client("user1", None, "3")
        self.assertEqual(self.mgr.set_inbound(2, "2")["factor"], "2")

    def test_failed_safety_backup_stops_purge_and_restore(self):
        from xfpanel import backup
        self.mgr.set_inbound(1, "1.5")
        made = backup.create_backup(self.mgr)
        original = backup.create_backup

        def broken(*args, **kwargs):
            raise core.FactorError("disk full", 500)

        backup.create_backup = broken
        try:
            with self.assertRaises(core.FactorError):
                self.mgr.purge(remove_service=False)
            self.mgr.set_inbound(1, "2")
            with self.assertRaises(core.FactorError):
                backup.restore_backup(self.mgr, made["name"])
        finally:
            backup.create_backup = original
        self.assertEqual(self.mgr.reader.live_inbound_scope(1)["factor"], "2")

    def test_negative_content_length_is_rejected_without_reading(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(b"POST /api/login HTTP/1.1\r\nHost: x\r\nX-Requested-With: XFPanel\r\n"
                         b"Content-Type: application/json\r\nContent-Length: -1\r\n\r\n")
            reply = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break            # the server answered and closed the connection
                reply += chunk
        self.assertTrue(reply.startswith(b"HTTP/1.1 400"), reply[:80])

    def test_global_client_conversion_clears_legacy_inbound_rule(self):
        # A legacy single-client rule on one inbound is converted to the global
        # email rule; it must not block or out-rank the global rule.
        self.mgr.cli_strict("enable", "--email", "user2", "--inbound-id", "1", "--factor", "3")
        result = self.mgr.set_global_client("user2", "2.25")
        self.assertEqual(result["mode"], "global_rule")
        self.assertEqual(result["cleared_inbound_rules"], [1])
        conn = sqlite3.connect(DB)
        try:
            rows = conn.execute("SELECT inbound_id, factor_ppm FROM xui_factor_rules WHERE email='user2' AND state='active'").fetchall()
        finally:
            conn.close()
        self.assertIn((0, 2250000), rows)
        self.assertNotIn((1, 3000000), rows)
        state = self.mgr.reader.client_state("user2", 1)
        self.assertTrue(state["global_rule"])
        self.assertEqual(self.mgr.set_client("user2", 1, "4")["mode"], "global_rule")
        self.assertEqual(self.mgr.reader.client_global_rule("user2")["factor"], "4")

    def test_same_host_overlapping_inbounds_allow_same_active_factor(self):
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(1,2,'',0)")
        conn.commit(); conn.close()
        self.mgr.set_inbound(1, "1.5")
        second = self.mgr.set_inbound(2, "1.5")
        self.assertEqual(second["factor"], "1.5")
        decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
        self.assertTrue(decision.ok, decision.err)
        self.assertIn("effective factor: 1.5", decision.out)

    def test_legacy_owner_accepts_a_different_factor_on_a_shared_inbound(self):
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(1,2,'',0)")
        conn.commit(); conn.close()
        self.mgr.set_inbound(1, "1.5")
        with self.assertRaises(core.FactorError):
            self.mgr.set_inbound(2, "2")  # skip, the default, still refuses
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        try:
            self.mgr._write_config(FACTOR_CFG, dict(original, multi_inbound_policy="legacy_owner"))
            status, body = self.c.post("/api/inbounds/set", {"ids": [2], "factor": "2"})
            self.assertEqual((status, body["ok"], body["failed"]), (200, 1, []), body)
            self.assertIn("legacy_owner", body["warnings"][0])
            decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
            self.assertIn("effective factor: 1.5", decision.out)  # the older registration owns user1
            own = self.mgr.cli("explain", "--email", "user4", "--inbound-id", "2")
            self.assertIn("effective factor: 2", own.out)
        finally:
            self.mgr._write_config(FACTOR_CFG, original)
            self.mgr.reader.invalidate()

    def test_engine_skips_when_one_shared_inbound_uses_default_factor_one(self):
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(1,2,'',0)")
        conn.commit(); conn.close()
        self.mgr.set_inbound(1, "1.5")
        decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
        self.assertTrue(decision.ok, decision.err)
        self.assertIn("inbound 1 (factor 1.5), inbound 2 (factor 1)", decision.out)
        self.assertIn("skipped under multi_inbound_policy=skip", decision.out)

    def test_engine_honors_min_and_max_when_all_overlapping_inbounds_have_rules(self):
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(1,2,'',0)")
        conn.commit(); conn.close()
        # Use the engine CLI directly: the panel intentionally refuses conflicting scopes.
        self.mgr.cli_strict("enable", "--email", "user1", "--inbound-id", "1", "--factor", "1.5")
        self.mgr.cli_strict("enable", "--email", "user1", "--inbound-id", "2", "--factor", "2")
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        try:
            for policy, expected in (("min", "1.5"), ("max", "2")):
                self.mgr._write_config(FACTOR_CFG, dict(original, multi_inbound_policy=policy))
                decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
                self.assertTrue(decision.ok, decision.err)
                self.assertIn("effective factor: " + expected, decision.out)
                self.assertNotIn("skipped under multi_inbound_policy", decision.out)
                self.assertIn("using factor " + expected + " under multi_inbound_policy=" + policy, decision.out)
        finally:
            self.mgr._write_config(FACTOR_CFG, original)
            self.mgr.reader.invalidate()

    def test_engine_070_min_policy_still_skips_when_overlapping_inbound_has_no_rule(self):
        # 0.7.0 documents an unscoped inbound as factor 1 for min/max, but the
        # bundled binary currently still skips this min case. Keep this regression
        # test so the UI does not overstate what min can do on this engine build.
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(1,2,'',0)")
        conn.commit(); conn.close()
        self.mgr.cli_strict("enable", "--email", "user1", "--inbound-id", "1", "--factor", "1.5")
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        try:
            self.mgr._write_config(FACTOR_CFG, dict(original, multi_inbound_policy="min"))
            decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
            self.assertTrue(decision.ok, decision.err)
            self.assertIn("skipped under multi_inbound_policy=min", decision.out)
        finally:
            self.mgr._write_config(FACTOR_CFG, original)
            self.mgr.reader.invalidate()

    def test_global_client_factor_resolves_same_host_multi_inbound_conflict(self):
        # Reproduce the user's case: same e-mail on two inbounds of one host,
        # with different inbound factors. Ordinary Xray counters must skip it;
        # the global per-email rule must then take precedence on both inbounds.
        conn = sqlite3.connect(DB)
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(1,2,'',0)")
        conn.commit(); conn.close()
        self.mgr.cli_strict("enable-all", "--inbound-id", "1", "--factor", "1")
        self.mgr.cli_strict("enable-all", "--inbound-id", "2", "--factor", "1.5")

        before = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
        self.assertTrue(before.ok, before.err)
        self.assertIn("skipped under multi_inbound_policy=skip", before.out)

        self.mgr.set_global_client("user1", "2")
        for inbound_id in (1, 2):
            decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", str(inbound_id))
            self.assertTrue(decision.ok, decision.err)
            self.assertIn("effective factor: 2", decision.out)
            self.assertNotIn("skipped under multi_inbound_policy=skip", decision.out)

    def test_inbound_scope_and_client_override(self):
        _, data = self.c.post("/api/inbounds/set", {"ids": [2], "factor": "2.5"})
        self.assertEqual(data["ok"], 1)
        _, ib = self.c.get("/api/inbounds")
        by_id = {i["id"]: i for i in ib["items"]}
        self.assertEqual((by_id[2]["factor"], by_id[2]["state"], by_id[2]["clients"]), ("2.5", "active", 4))
        self.assertIsNone(by_id[1]["factor"])
        # a client inside the scope gets its own factor, which beats the inbound's
        _, data = self.c.post("/api/clients/set", {"items": [{"email": "user5", "inbound_id": 2}], "factor": "4"})
        self.assertEqual(data["ok"], 1, data)
        _, lst = self.c.get("/api/clients?inbound_id=2")
        eff = {i["email"]: (i["factor"], i["source"]) for i in lst["items"]}
        self.assertEqual(eff["user5"], ("4", "global_client"))
        self.assertEqual(eff["user6"], ("2.5", "scope"))
        # removing the client factor falls back to the inbound factor
        self.c.post("/api/clients/remove", {"items": [{"email": "user5"}]})
        _, lst = self.c.get("/api/clients?q=user5")
        self.assertEqual((lst["items"][0]["factor"], lst["items"][0]["source"]), ("2.5", "scope"))
        # changing the inbound factor updates every member
        self.c.post("/api/inbounds/set", {"ids": [2], "factor": "3"})
        _, lst = self.c.get("/api/clients?inbound_id=2&state=scope")
        self.assertTrue(all(i["factor"] == "3" for i in lst["items"]) and lst["total"] == 4)

    def test_remove_inbound_keeps_client_rules(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user2", "inbound_id": 1}], "factor": "7"})
        self.c.post("/api/inbounds/set", {"ids": [2], "factor": "2"})
        _, data = self.c.post("/api/inbounds/remove", {"ids": [2]})
        self.assertEqual(data["ok"], 1)
        _, lst = self.c.get("/api/clients?state=factored")
        self.assertEqual({i["email"]: i["factor"] for i in lst["items"]}, {"user2": "7"})
        # now remove inbound 1's scope-less state: the client rule must survive a scope removal on its inbound
        self.c.post("/api/inbounds/set", {"ids": [1], "factor": "2"})
        self.c.post("/api/inbounds/remove", {"ids": [1]})
        _, lst = self.c.get("/api/clients?state=factored")
        self.assertEqual({i["email"]: i["factor"] for i in lst["items"]}, {"user2": "7"})

    def test_changing_inbound_factor_keeps_client_specific_factor(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user5", "inbound_id": 2}], "factor": "7"})
        self.c.post("/api/inbounds/set", {"ids": [2], "factor": "2"})
        _, data = self.c.post("/api/inbounds/set", {"ids": [2], "factor": "3"})
        self.assertEqual((data["ok"], data["failed"]), (1, []))
        _, lst = self.c.get("/api/clients?inbound_id=2")
        eff = {i["email"]: (i["factor"], i["source"]) for i in lst["items"]}
        self.assertEqual(eff["user5"][0], "7")
        self.assertEqual(eff["user4"], ("3", "scope"))
        _, ov = self.c.get("/api/overview")
        self.assertEqual(ov["inbound_scopes_active"], 1)  # never two stacked scopes
        # removing a factor that does not exist is reported, not fatal
        _, data = self.c.post("/api/inbounds/remove", {"ids": [3]})
        self.assertEqual((data["ok"], len(data["failed"])), (0, 1))

    def test_pagination_and_search(self):
        _, page = self.c.get("/api/clients?size=10&page=1")
        self.assertEqual((page["total"], page["pages"], len(page["items"])), (7, 1, 7))
        # 25 is the fallback for sizes that are not offered
        _, page = self.c.get("/api/clients?size=3")
        self.assertEqual(page["size"], 25)
        _, page = self.c.get("/api/clients?q=user%25")  # literal percent must not act as wildcard
        self.assertEqual(page["total"], 0)
        _, page = self.c.get("/api/inbounds?q=trojan_")
        self.assertEqual(page["total"], 1)

    def test_bulk_set_and_remove(self):
        items = [{"email": "user%d" % i, "inbound_id": 1 if i <= 3 else 2} for i in range(1, 8)]
        _, data = self.c.post("/api/clients/set", {"items": items, "factor": "1.2"})
        self.assertEqual((data["ok"], data["failed"]), (7, []))
        _, ov = self.c.get("/api/overview")
        self.assertEqual((ov["client_rules_active"], ov["factored_clients"]), (7, 7))
        _, data = self.c.post("/api/clients/remove", {"items": items[:4]})
        self.assertEqual(data["ok"], 4)
        _, ov = self.c.get("/api/overview")
        self.assertEqual(ov["client_rules_active"], 3)

    def test_clear_all(self):
        self.c.post("/api/inbounds/set", {"ids": [1], "factor": "2"})
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "3"})
        self.c.post("/api/clients/set", {"items": [{"email": "user4"}], "factor": "3"})
        status, data = self.c.post("/api/actions/clear-all")
        self.assertEqual(status, 200)
        _, ov = self.c.get("/api/overview")
        self.assertEqual((ov["inbound_scopes_active"], ov["client_rules_active"], ov["overrides_active"], ov["factored_clients"]), (0, 0, 0, 0))
        # clearing when nothing exists is not an error
        self.assertEqual(self.c.post("/api/actions/clear-all")[0], 200)

    def test_disable_enable_cycle(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        self.assertEqual(self.c.post("/api/actions/disable")[0], 200)
        _, ov = self.c.get("/api/overview")
        self.assertEqual((ov["client_rules_active"], ov["client_rules_paused"]), (0, 1))
        _, lst = self.c.get("/api/clients?state=factored")
        self.assertEqual(lst["items"][0]["state"], "paused")
        self.assertEqual(self.c.post("/api/actions/enable")[0], 200)
        _, ov = self.c.get("/api/overview")
        self.assertEqual((ov["client_rules_active"], ov["client_rules_paused"]), (1, 0))

    def test_traffic_is_really_multiplied(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        db = sqlite3.connect(DB)
        db.execute("update client_traffics set up = up + 1000, down = down + 3000 where email = 'user1'")
        db.commit()
        db.close()
        self.mgr.cli_strict("tick")
        db = sqlite3.connect(DB)
        up, down = db.execute("select up, down from client_traffics where email='user1'").fetchone()
        db.close()
        self.assertEqual((up, down), (3000, 8000))  # 1000+1000*2, 2000+... new traffic counted twice
        _, ov = self.c.get("/api/overview/impact")
        self.assertEqual((ov["applications"], ov["extra_bytes"]), (1, 4000))
        _, ev = self.c.get("/api/events?kind=traffic_applied")
        self.assertEqual((ev["total"], ev["items"][0]["email"], ev["items"][0]["extra_bytes"]), (1, "user1", 4000))

    def test_factor_math_is_exact_for_every_factor(self):
        """Extra traffic must equal floor(sum(delta) * (factor-1)) per direction, remainders carried between ticks."""
        factors = ["1", "1.000001", "1.5", "2.333333", "3", "7.25", "100.123456"]
        steps = [(3, 7), (1001, 1), (999999, 123457), (5, 5)]
        for index, text in enumerate(factors):
            email = "user%d" % (index + 1)
            self.assertEqual(self.c.post("/api/clients/set", {"items": [{"email": email}], "factor": text})[0], 200, text)
            whole, _, frac = text.partition(".")
            extra_ppm = int(whole) * 1_000_000 + int((frac + "000000")[:6]) - 1_000_000
            db = sqlite3.connect(DB)
            base_up, base_down = db.execute("select up, down from client_traffics where email=?", (email,)).fetchone()
            db.close()
            sum_up = sum_down = 0
            for du, dd in steps:
                db = sqlite3.connect(DB)
                db.execute("update client_traffics set up = up + ?, down = down + ? where email = ?", (du, dd, email))
                db.commit()
                db.close()
                sum_up += du
                sum_down += dd
                self.mgr.cli_strict("tick")
                db = sqlite3.connect(DB)
                up, down = db.execute("select up, down from client_traffics where email=?", (email,)).fetchone()
                db.close()
                # The engine adds its own extra to the counter; the next real delta is measured from that baseline.
                self.assertEqual(up, base_up + sum_up + sum_up * extra_ppm // 1_000_000, "up factor %s after %s" % (text, (du, dd)))
                self.assertEqual(down, base_down + sum_down + sum_down * extra_ppm // 1_000_000, "down factor %s after %s" % (text, (du, dd)))

    def test_extra_traffic_is_read_from_both_event_formats(self):
        self.assertEqual(core.extra_from_message("traffic id 1 inbound 2 email a extra_up=10 extra_down=30"), 40)
        self.assertEqual(core.extra_from_message("traffic id 1 inbound 2 email a extra_up=10 extra_down=30 extra_all_time=40"), 40)
        self.assertEqual(core.extra_from_message("traffic id 1 inbound 2 email a extra_all_time=77"), 77)
        self.assertIsNone(core.extra_from_message("rule enabled"))
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        db = sqlite3.connect(DB)
        for message in ("traffic id 1 inbound 1 email user1 extra_up=10 extra_down=30",
                        "traffic id 1 inbound 1 email user1 extra_up=1 extra_down=2 extra_all_time=3",
                        "traffic id 1 inbound 1 email user1 extra_all_time=70"):
            db.execute("insert into xui_factor_events(rule_id, event_type, message, created_at) values (NULL, 'traffic_applied', ?, strftime('%s','now'))", (message,))
        db.commit()
        db.close()
        self.mgr.reader.invalidate()
        # A pre-24h row contributes to the retained-history total, not the daily metric.
        db = sqlite3.connect(DB)
        db.execute("insert into xui_factor_events(rule_id,event_type,message,created_at) values (NULL,'traffic_applied','traffic id 1 inbound 1 email old extra_up=200 extra_down=300',?)", (int(__import__('time').time()) - 172800,))
        db.commit()
        db.close()
        self.mgr.reader.invalidate()
        _, ov = self.c.get("/api/overview/impact")
        self.assertEqual((ov["applications"], ov["extra_bytes"], ov["applications_24h"], ov["extra_bytes_24h"]), (4, 40 + 3 + 70 + 500, 3, 113))

    def test_aggregated_events_count_every_tick_they_hold(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        now = int(__import__('time').time())
        db = sqlite3.connect(DB)
        db.executemany(
            "insert into xui_factor_events(rule_id,event_type,message,created_at) values (NULL,'traffic_applied',?,?)",
            [("traffic id 1 inbound 1 email user1 extra_up=10 extra_down=20 ticks=720", now - 60),
             ("traffic id 1 inbound 1 email user1 extra_up=1 extra_down=2 ticks=5", now - 2 * 86400),
             ("traffic id 1 inbound 1 email user1 extra_up=3 extra_down=4", now - 30)],
        )
        db.commit()
        db.close()
        self.mgr.reader.invalidate()

        _, impact = self.c.get("/api/overview/impact")
        self.assertEqual(
            (impact["applications"], impact["extra_bytes"], impact["applications_24h"], impact["extra_bytes_24h"]),
            (726, 40, 721, 37),
        )

    def test_legacy_cumulative_extra_snapshots_are_counted_as_deltas(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        now = int(__import__('time').time())
        db = sqlite3.connect(DB)
        events = [
            # Legacy extra_all_time is a cumulative snapshot for one traffic id.
            (77, "traffic id 77 inbound 1 email legacy extra_all_time=100", now - 2 * 86400),
            (77, "traffic id 77 inbound 1 email legacy extra_all_time=130", now - 20 * 3600),
            (77, "traffic id 77 inbound 1 email legacy extra_all_time=160", now - 2 * 3600),
            # New engine events already contain per-tick extra-byte deltas.
            (88, "traffic id 88 inbound 1 email modern extra_up=10 extra_down=20", now - 3600),
        ]
        db.executemany(
            "insert into xui_factor_events(rule_id,event_type,message,created_at) values (NULL,'traffic_applied',?,?)",
            [(message, created_at) for _, message, created_at in events],
        )
        db.commit()
        db.close()
        self.mgr.reader.invalidate()

        _, impact = self.c.get("/api/overview/impact")
        # The legacy snapshots contribute 160 bytes total, not 100+130+160.
        self.assertEqual(
            (impact["applications"], impact["extra_bytes"], impact["applications_24h"], impact["extra_bytes_24h"]),
            (4, 190, 3, 90),
        )

    def test_factor_below_one_is_refused_with_a_clear_message(self):
        for bad in ("0.5", "0", "0.999999", "-1"):
            status, body = self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": bad})
            self.assertNotEqual(status, 200, bad)
            self.assertTrue(body.get("error") or body.get("message"), bad)

    def test_clients_follow_the_3xui_order(self):
        db = sqlite3.connect(DB)
        db.execute("update clients set id = id + 100 where email = 'user1'")  # created last in 3x-ui
        db.execute("update client_inbounds set client_id = client_id + 100 where client_id = 1")
        db.commit()
        db.close()
        _, lst = self.c.get("/api/clients?size=50")
        self.assertEqual([i["email"] for i in lst["items"]], ["user2", "user3", "user4", "user5", "user6", "user7", "user1"])
        _, one = self.c.get("/api/clients?q=user1")
        self.assertEqual([i["email"] for i in one["items"]], ["user1"])
        _, inb = self.c.get("/api/clients?inbound_id=1")
        self.assertEqual([i["email"] for i in inb["items"]], ["user2", "user3", "user1"])

    def test_factor_storage_status_reports_config_and_sqlite_metrics(self):
        status, data = self.c.get("/api/factor/storage?metrics=1")
        self.assertEqual(status, 200, data)
        self.assertIn(data["poll_interval"], ("5s", "10s", "15s", "30s"))
        self.assertIn(data["audit_retention"], ("6h", "12h", "24h", "3d", "7d", "30d"))
        self.assertIn("db_total_bytes", data)
        self.assertIn("events_total", data)
        self.assertIn("traffic_applied_events", data)
        self.assertTrue(data["metrics_available"])

    def test_factor_storage_settings_preserve_database_and_restart_service(self):
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        original_status = self.mgr.service_status
        original_systemctl = self.mgr._systemctl
        restarts = []
        self.mgr.service_status = lambda: {"active": "active", "enabled": "enabled", "installed": True}
        self.mgr._systemctl = lambda *args, **kwargs: (restarts.append(args) or core.Result(0, "", ""))
        try:
            status, body = self.c.post("/api/factor/storage", {"poll_interval": "15s", "audit_retention": "24h"})
            self.assertEqual(status, 200, body)
            with open(FACTOR_CFG, encoding="utf-8") as fh:
                updated = json.load(fh)
            self.assertEqual(updated["poll_interval"], "15s")
            self.assertEqual(updated["audit_retention"], "24h")
            self.assertIs(updated["auto_cleanup"], True)
            self.assertEqual(updated["database_path"], DB)
            self.assertEqual(updated["database_backend"], "sqlite")
            self.assertTrue(body["restarted"])
            self.assertIn(("restart", settings.FACTOR_SERVICE), restarts)
        finally:
            self.mgr._write_config(FACTOR_CFG, original)
            self.mgr.reader.invalidate()
            self.mgr.service_status = original_status
            self.mgr._systemctl = original_systemctl

    def test_audit_retention_prunes_old_events_without_changing_3xui_counters(self):
        self.mgr.cli_strict("enable", "--email", "user1", "--inbound-id", "1", "--factor", "1.5")
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        try:
            tuned = dict(original, poll_interval="15s", audit_retention="24h", auto_cleanup=True)
            self.mgr._write_config(FACTOR_CFG, tuned)
            now = int(__import__('time').time())
            db = sqlite3.connect(DB)
            db.execute(
                "INSERT INTO xui_factor_events(rule_id,event_type,message,created_at) VALUES(NULL,'traffic_applied','old retention event',?)",
                (now - 3 * 86400,),
            )
            db.execute(
                "INSERT INTO xui_factor_events(rule_id,event_type,message,created_at) VALUES(NULL,'traffic_applied','recent retention event',?)",
                (now - 3600,),
            )
            counters_before = db.execute("SELECT up,down FROM client_traffics WHERE email='user1'").fetchone()
            db.commit(); db.close()

            cleaned = self.mgr.cli("cleanup", timeout=60)
            self.assertTrue(cleaned.ok, cleaned.err or cleaned.out)
            db = sqlite3.connect(DB)
            messages = [row[0] for row in db.execute(
                "SELECT message FROM xui_factor_events WHERE message LIKE '%retention event'"
            )]
            counters_after = db.execute("SELECT up,down FROM client_traffics WHERE email='user1'").fetchone()
            self.assertEqual(messages, ["recent retention event"])
            self.assertEqual(counters_after, counters_before)
            db.close()

            vacuum = self.mgr.cli("cleanup", "--vacuum", timeout=60)
            self.assertTrue(vacuum.ok, vacuum.err or vacuum.out)
            db = sqlite3.connect(DB)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT up,down FROM client_traffics WHERE email='user1'").fetchone(), counters_before)
            db.close()
        finally:
            self.mgr._write_config(FACTOR_CFG, original)
            self.mgr.reader.invalidate()

    def test_multi_inbound_policy_status_defaults_to_skip(self):
        status, body = self.c.get("/api/factor/policy")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["policy"], "skip")
        self.assertTrue(body["valid"])
        self.assertEqual(body["allowed"], ["skip", "min", "max", "legacy_owner"])
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            self.assertNotIn("multi_inbound_policy", json.load(fh))

    def test_multi_inbound_policy_updates_config_preserves_other_settings_and_restarts(self):
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        original_status = self.mgr.service_status
        original_systemctl = self.mgr._systemctl
        restarts = []
        self.mgr.service_status = lambda: {"active": "active", "enabled": "enabled", "installed": True}
        self.mgr._systemctl = lambda *args, **kwargs: (restarts.append(args) or core.Result(0, "", ""))
        try:
            status, body = self.c.post("/api/factor/policy", {"policy": "max"})
            self.assertEqual(status, 200, body)
            self.assertEqual(body["policy"], "max")
            self.assertTrue(body["valid"])
            self.assertTrue(body["changed"])
            self.assertTrue(body["restarted"])
            with open(FACTOR_CFG, encoding="utf-8") as fh:
                updated = json.load(fh)
            self.assertEqual(updated["multi_inbound_policy"], "max")
            # The compatibility policy is persisted by the same API and restarts the sidecar once.
            status, legacy = self.c.post("/api/factor/policy", {"policy": "legacy_owner"})
            self.assertEqual(status, 200, legacy)
            self.assertEqual(legacy["policy"], "legacy_owner")
            self.assertTrue(legacy["changed"])
            self.assertTrue(legacy["restarted"])
            with open(FACTOR_CFG, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["multi_inbound_policy"], "legacy_owner")
            self.assertEqual(saved["database_path"], DB)
            self.assertEqual(saved["database_backend"], "sqlite")
            self.assertEqual(saved["poll_interval"], "5s")
            self.assertEqual(restarts, [("restart", settings.FACTOR_SERVICE), ("restart", settings.FACTOR_SERVICE)])

            # Re-saving the selected policy is idempotent and does not restart.
            status, body = self.c.post("/api/factor/policy", {"policy": "legacy_owner"})
            self.assertEqual(status, 200, body)
            self.assertFalse(body["changed"])
            self.assertFalse(body["restarted"])
            self.assertEqual(len(restarts), 2)
        finally:
            self.mgr._write_config(FACTOR_CFG, original)
            self.mgr.reader.invalidate()
            self.mgr.service_status = original_status
            self.mgr._systemctl = original_systemctl

    def test_multi_inbound_policy_rejects_invalid_values_without_writing(self):
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        for value in ("average", "MAXIMUM", 1, None, ""):
            status, body = self.c.post("/api/factor/policy", {"policy": value})
            self.assertEqual(status, 400, (value, body))
            with open(FACTOR_CFG, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), original)

    def test_multi_inbound_policy_rolls_back_when_restart_fails(self):
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        original_status = self.mgr.service_status
        original_systemctl = self.mgr._systemctl
        attempts = []
        self.mgr.service_status = lambda: {"active": "active", "enabled": "enabled", "installed": True}
        def fail_restart(*args, **kwargs):
            attempts.append(args)
            return core.Result(1, "", "simulated restart failure")
        self.mgr._systemctl = fail_restart
        try:
            status, body = self.c.post("/api/factor/policy", {"policy": "min"})
            self.assertEqual(status, 500, body)
            with open(FACTOR_CFG, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), original)
            self.assertEqual(len(attempts), 2)  # failed change + rollback restart
        finally:
            self.mgr.service_status = original_status
            self.mgr._systemctl = original_systemctl
            self.mgr.reader.invalidate()

    def test_factor_storage_settings_reject_invalid_values_without_writing(self):
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        status, body = self.c.post("/api/factor/storage", {"poll_interval": "1s", "audit_retention": "999d"})
        self.assertEqual(status, 400, body)
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), original)

    def test_factor_storage_settings_roll_back_when_restart_fails(self):
        with open(FACTOR_CFG, encoding="utf-8") as fh:
            original = json.load(fh)
        original_status = self.mgr.service_status
        original_systemctl = self.mgr._systemctl
        attempts = []
        self.mgr.service_status = lambda: {"active": "active", "enabled": "enabled", "installed": True}
        def fail_restart(*args, **kwargs):
            attempts.append(args)
            return core.Result(1, "", "simulated restart failure")
        self.mgr._systemctl = fail_restart
        try:
            status, body = self.c.post("/api/factor/storage", {"poll_interval": "15s", "audit_retention": "24h"})
            self.assertEqual(status, 500, body)
            with open(FACTOR_CFG, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), original)
            self.assertEqual(len(attempts), 2)  # failed new config restart + rollback restart
        finally:
            self.mgr.service_status = original_status
            self.mgr._systemctl = original_systemctl
            self.mgr.reader.invalidate()

    def test_optional_fonts_are_served_safely(self):
        status, body, resp = self.c.call("GET", "/fonts.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", resp.getheader("Content-Type"))
        fonts = tempfile.mkdtemp(prefix="xfp-fonts-")
        with open(os.path.join(fonts, "Vazirmatn-Regular.woff2"), "wb") as fh:
            fh.write(b"wOF2-test")
        with open(os.path.join(fonts, "notes.txt"), "w") as fh:
            fh.write("secret")
        old = server.FONT_DIR
        server.FONT_DIR = fonts
        try:
            _, css, _ = self.c.call("GET", "/fonts.css")
            css = css.decode() if isinstance(css, bytes) else css
            self.assertIn('font-family:"Vazirmatn"', css)
            self.assertNotIn("notes", css)
            status, data, resp = self.c.call("GET", "/fonts/Vazirmatn-Regular.woff2")
            self.assertEqual((status, data), (200, b"wOF2-test"))
            self.assertEqual(resp.getheader("Content-Type"), "font/woff2")
            for bad in ("/fonts/notes.txt", "/fonts/..%2f..%2fetc%2fpasswd", "/fonts/../app.py", "/fonts/missing.woff2"):
                self.assertEqual(self.c.call("GET", bad)[0], 404, bad)
        finally:
            server.FONT_DIR = old
            shutil.rmtree(fonts, ignore_errors=True)

    def test_clients_can_belong_to_several_inbounds(self):
        """3x-ui 3.x links clients to inbounds many-to-many; counts and filters must follow client_inbounds."""
        db = sqlite3.connect(DB)
        db.execute("insert into client_inbounds values (1, 2, '', 0)")      # user1 is also on inbound 2
        db.execute("insert into client_inbounds values (1, 3, '', 0)")      # ... and on the otherwise empty inbound 3
        db.commit()
        db.close()
        _, inb = self.c.get("/api/inbounds?size=50")
        counts = {i["id"]: i["clients"] for i in inb["items"]}
        self.assertEqual(counts, {1: 3, 2: 5, 3: 1})
        _, lst = self.c.get("/api/clients?inbound_id=3")
        self.assertEqual([c["email"] for c in lst["items"]], ["user1"])
        _, lst = self.c.get("/api/clients?inbound_id=2&size=50")
        self.assertEqual(sorted(c["email"] for c in lst["items"]), ["user1", "user4", "user5", "user6", "user7"])
        _, lst = self.c.get("/api/clients?q=user1")
        self.assertEqual(lst["items"][0]["inbound_ids"], [1, 2, 3])
        self.assertEqual(lst["total"], 1)

    def test_xuifactor_070_node_traffic_is_factored_per_node(self):
        # Exercise the actual 0.7.0 per-node counter path on a Master database.
        conn = sqlite3.connect(DB)
        conn.execute("ALTER TABLE inbounds ADD COLUMN node_id INTEGER DEFAULT 0")
        conn.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY, name TEXT, enable INTEGER DEFAULT 1)")
        conn.execute("CREATE TABLE node_client_traffics(id INTEGER PRIMARY KEY AUTOINCREMENT,node_id INTEGER,email TEXT,up INTEGER,down INTEGER,UNIQUE(node_id,email))")
        conn.executemany("INSERT INTO nodes(id,name,enable) VALUES(?,?,1)", [(1, "node-de"), (2, "node-us")])
        conn.execute("UPDATE inbounds SET node_id=1 WHERE id=2")
        conn.execute("UPDATE inbounds SET node_id=2 WHERE id=3")
        conn.execute("INSERT INTO node_client_traffics(node_id,email,up,down) VALUES(1,'user4',1000,1500),(2,'user4',2000,2500)")
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(4,3,'',0)")
        conn.commit(); conn.close()
        self.mgr.reader.invalidate()
        self.assertEqual(self.mgr.node_info()["role"], "master")
        with open(FACTOR_CFG) as fh:
            self.assertFalse(json.load(fh).get("factor_on_managed_node", False))

        self.mgr.cli_strict("enable-all", "--inbound-id", "2", "--factor", "2", "--once")
        self.mgr.cli_strict("enable-all", "--inbound-id", "3", "--factor", "3", "--once")
        # Simulate the 3x-ui Master merging new cumulative traffic from each Node.
        conn = sqlite3.connect(DB)
        conn.execute("UPDATE node_client_traffics SET up=up+100,down=down+50 WHERE node_id=1 AND email='user4'")
        conn.execute("UPDATE node_client_traffics SET up=up+200,down=down+80 WHERE node_id=2 AND email='user4'")
        conn.execute("UPDATE client_traffics SET up=up+300,down=down+130 WHERE email='user4'")
        conn.commit(); conn.close()

        tick = self.mgr.cli("tick", timeout=60)
        self.assertTrue(tick.ok, tick.err or tick.out)
        conn = sqlite3.connect(DB)
        counters = conn.execute("SELECT up,down FROM client_traffics WHERE email='user4'").fetchone()
        applied = conn.execute("SELECT message FROM xui_factor_events WHERE event_type='traffic_applied'").fetchall()
        per_node = conn.execute("SELECT COUNT(*) FROM xui_factor_rule_client_nodes WHERE traffic_id=4").fetchone()[0]
        conn.close()
        self.assertEqual(counters, (1800, 2340))  # initial 1000/2000 + merged delta + factor extra
        self.assertGreaterEqual(per_node, 2)
        self.assertTrue(any("extra_up=500" in row[0] and "extra_down=210" in row[0] for row in applied), applied)
        dry = self.mgr.cli("reconcile", "--dry-run", timeout=60)
        self.assertTrue(dry.ok, dry.err or dry.out)
        self.assertTrue(self.mgr.cli("doctor", timeout=30).ok)

    def test_master_global_client_rule_factors_local_and_remote_deltas(self):
        # Master aggregates local traffic and remote node deltas into client_traffics.
        conn = sqlite3.connect(DB)
        conn.execute("ALTER TABLE inbounds ADD COLUMN node_id INTEGER DEFAULT 0")
        conn.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY, name TEXT, enable INTEGER DEFAULT 1)")
        conn.execute("CREATE TABLE node_client_traffics(id INTEGER PRIMARY KEY AUTOINCREMENT,node_id INTEGER,email TEXT,up INTEGER,down INTEGER,UNIQUE(node_id,email))")
        conn.execute("INSERT INTO nodes(id,name,enable) VALUES(20,'node-20',1)")
        conn.execute("UPDATE inbounds SET node_id=20 WHERE id=2")
        conn.execute("INSERT INTO node_client_traffics(node_id,email,up,down) VALUES(20,'user4',1000,1500)")
        # user4 is attached to one local and one remote inbound.
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(4,1,'',0)")
        conn.commit(); conn.close()
        self.assertEqual(self.mgr.node_info()["role"], "master")
        self.mgr.set_global_client("user4", "2")

        conn = sqlite3.connect(DB)
        # Remote delta is 100/50; local delta is 30/20. The Master aggregate
        # therefore rises by 130/70 while the node table reports only 100/50.
        conn.execute("UPDATE node_client_traffics SET up=up+100,down=down+50 WHERE node_id=20 AND email='user4'")
        conn.execute("UPDATE client_traffics SET up=up+130,down=down+70 WHERE email='user4'")
        conn.commit(); conn.close()
        tick = self.mgr.cli("tick", timeout=60)
        self.assertTrue(tick.ok, tick.err or tick.out)
        conn = sqlite3.connect(DB)
        counters = conn.execute("SELECT up,down FROM client_traffics WHERE email='user4'").fetchone()
        applied = conn.execute("SELECT message FROM xui_factor_events WHERE event_type='traffic_applied'").fetchall()
        conn.close()
        self.assertEqual(counters, (1260, 2140))
        self.assertTrue(any("extra_up=130" in row[0] and "extra_down=70" in row[0] for row in applied), applied)

    def test_cli_global_client_factor_commands(self):
        from xfpanel import cli
        self.mgr.set_inbound(1, "1.5")
        self.assertEqual(cli.run(["set-global-client", "user1", "2"]), 0)
        decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
        self.assertTrue(decision.ok, decision.err)
        self.assertIn("effective factor: 2", decision.out)
        self.assertEqual(cli.run(["remove-global-client", "user1"]), 0)
        decision = self.mgr.cli("explain", "--email", "user1", "--inbound-id", "1")
        self.assertTrue(decision.ok, decision.err)
        self.assertIn("effective factor: 1.5", decision.out)

    def test_global_client_conversion_rolls_back_if_global_enable_fails(self):
        self.mgr.cli_strict("enable", "--email", "user2", "--inbound-id", "1", "--factor", "3")
        original = self.mgr.cli

        def fail_global_enable(*args, **kwargs):
            if args and args[0] == "enable" and "--email" in args and "--inbound-id" not in args and args[-1] == "2":
                return core.Result(1, "", "forced global enable failure")
            return original(*args, **kwargs)

        self.mgr.cli = fail_global_enable
        try:
            with self.assertRaises(core.FactorError):
                self.mgr.set_global_client("user2", "2")
        finally:
            self.mgr.cli = original
        state = self.mgr.reader.client_state("user2", 1)
        self.assertTrue(state["own_rule"], "the previous inbound rule must be restored")
        self.assertFalse(state["global_rule"])
        decision = self.mgr.cli("explain", "--email", "user2", "--inbound-id", "1")
        self.assertIn("effective factor: 3", decision.out)

    def test_master_global_client_rule_covers_local_and_remote_nodes(self):
        conn = sqlite3.connect(DB)
        conn.execute("ALTER TABLE inbounds ADD COLUMN node_id INTEGER DEFAULT 0")
        conn.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY, name TEXT, enable INTEGER DEFAULT 1)")
        conn.execute("INSERT INTO nodes(id,name,enable) VALUES(20,'node-20',1)")
        conn.execute("UPDATE inbounds SET node_id=20 WHERE id=2")
        # Client 4 exists on local inbounds 1/3 and remote Node inbound 2.
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(4,1,'',0)")
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(4,3,'',0)")
        conn.commit(); conn.close()

        self.assertEqual(self.mgr.node_info()["role"], "master")
        result = self.mgr.set_global_client("user4", "2")
        self.assertEqual(result["mode"], "global_rule")
        for iid in (1, 2, 3):
            decision = self.mgr.cli("explain", "--email", "user4", "--inbound-id", str(iid))
            self.assertTrue(decision.ok, decision.err)
            self.assertIn("2", decision.out, "Inbound {}: {}".format(iid, decision.out))
        _, clients = self.c.get("/api/clients?q=user4&size=50")
        user = next(x for x in clients["items"] if x["email"] == "user4")
        self.assertEqual((user["source"], user["factor"], user["global_client"]), ("global_client", "2", True))

    def test_node_factoring_switch(self):
        status, info = self.c.get("/api/node")
        self.assertEqual(status, 200)
        self.assertIn(info["role"], ("standalone", "master", "unknown"))
        self.assertIs(info["factor_on_managed_node"], False)
        os.chmod(FACTOR_CFG, 0o600)
        # A Master (and standalone panel) must never enable node-side factoring.
        status, body = self.c.post("/api/actions/node-factor", {"enabled": True})
        self.assertEqual(status, 409)
        with open(FACTOR_CFG) as fh:
            self.assertIs(json.load(fh).get("factor_on_managed_node", False), False)
        # A real managed Node may enable/disable its own sidecar.
        original = self.mgr.node_info
        def fake_node_info():
            with open(FACTOR_CFG) as fh:
                current = json.load(fh).get("factor_on_managed_node", False)
            return {"role": "node", "nodes": 0, "factor_on_managed_node": current}
        self.mgr.node_info = fake_node_info
        status, info = self.c.post("/api/actions/node-factor", {"enabled": True})
        self.assertEqual(status, 200)
        self.assertEqual((info["factor_on_managed_node"], info["changed"]), (True, True))
        with open(FACTOR_CFG) as fh:
            self.assertIs(json.load(fh)["factor_on_managed_node"], True)
        self.assertEqual(os.stat(FACTOR_CFG).st_mode & 0o777, 0o600)
        self.assertTrue(self.mgr.cli("doctor").ok)
        self.assertIs(self.c.post("/api/actions/node-factor", {"enabled": True})[1]["changed"], False)
        self.assertIs(self.c.post("/api/actions/node-factor", {"enabled": False})[1]["factor_on_managed_node"], False)
        self.mgr.node_info = original
        for bad in ("yes", 1, None):
            self.assertNotEqual(self.c.post("/api/actions/node-factor", {"enabled": bad})[0], 200, bad)

    def test_master_shared_client_has_independent_node_factors(self):
        # Master has one local inbound and one inbound owned by a remote Node.
        conn = sqlite3.connect(DB)
        conn.execute("ALTER TABLE inbounds ADD COLUMN node_id INTEGER DEFAULT 0")
        conn.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY, name TEXT, enable INTEGER DEFAULT 1)")
        conn.execute("INSERT INTO nodes(id,name,enable) VALUES(20,'node-20',1)")
        conn.execute("UPDATE inbounds SET node_id=20 WHERE id=2")
        # user4 has the same 3x-ui identity on both the Master and the Node.
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(4,1,'',0)")
        conn.execute("INSERT INTO client_inbounds(client_id,inbound_id,flow_override,created_at) VALUES(4,3,'',0)")
        conn.commit(); conn.close()

        self.assertEqual(self.mgr.node_info()["role"], "master")
        # A client factor is one factor for the Master and every Node.
        self.mgr.set_client("user4", 1, "2")
        self.mgr.set_client("user4", 2, "3")
        _, clients = self.c.get("/api/clients?q=user4&size=50")
        item = next(x for x in clients["items"] if x["email"] == "user4")
        self.assertEqual((item["source"], item["factor"]), ("global_client", "3"))
        status, result = self.c.post("/api/clients/remove", {"items": [{"email": "user4", "inbound_id": 2}]})
        self.assertEqual((status, result["ok"]), (200, 1), result)
        self.assertIsNone(self.mgr.reader.client_global_rule("user4"))

        # A scope on another Node is not an overlap; a scope on the same host is.
        self.mgr.set_inbound(1, "2")
        self.assertEqual(self.mgr.reader.inbound_overlap(2), {})
        self.assertEqual(self.mgr.reader.inbound_overlap(3), {1: 1})

    def test_events_filters(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        _, ev = self.c.get("/api/events?kind=all&size=10")
        self.assertGreaterEqual(ev["total"], 1)
        self.assertIn("rule_enabled", ev["types"])
        _, ev = self.c.get("/api/events?kind=rule_disabled")
        self.assertEqual(ev["total"], 0)

    def test_purge_drops_tables(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        status, data = self.c.post("/api/actions/purge", {"confirm": "no"})
        self.assertEqual(status, 400)
        status, data = self.c.post("/api/actions/purge", {"confirm": "DELETE"})
        self.assertEqual(status, 200, data)
        self.assertIn("xui_factor_rules", data["dropped"])
        db = sqlite3.connect(DB)
        left = [r[0] for r in db.execute("select name from sqlite_master where name like 'xui_factor%'")]
        # 3x-ui's own tables must be untouched
        panel_tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        db.close()
        self.assertEqual(left, [])
        self.assertTrue({"inbounds", "client_traffics", "clients"} <= panel_tables)
        _, ov = self.c.get("/api/overview")
        self.assertFalse(ov["tables"])
        self.assertEqual(self.c.get("/api/clients")[1]["total"], 7)
        # the feature can be brought back afterwards
        self.assertEqual(self.c.post("/api/clients/set", {"items": [{"email": "user2"}], "factor": "2"})[0], 200)

    def test_account_change(self):
        status, data = self.c.post("/api/account", {"current_password": "wrong", "password": "new-password-9"})
        self.assertEqual(status, 403)
        status, data = self.c.post("/api/account", {"current_password": "secret-pass-1", "password": "short"})
        self.assertEqual(status, 400)
        status, data = self.c.post("/api/account", {"current_password": "secret-pass-1", "username": "boss", "password": "new-password-9"})
        self.assertEqual(status, 200)
        self.assertEqual(self.c.get("/api/overview")[0], 401)  # old session invalidated
        fresh = Client(self.port)
        self.assertEqual(fresh.post("/api/login", {"username": "boss", "password": "new-password-9"})[0], 200)
        # restore for the other tests
        settings.save_panel_config(settings.ensure_secret({**settings.DEFAULTS, "username": "admin",
                                                           "password_hash": auth.hash_password("secret-pass-1")}))

    def test_doctor_and_cleanup(self):
        _, data = self.c.post("/api/actions/doctor")
        self.assertIn("Doctor", data["output"])
        status, data = self.c.post("/api/actions/cleanup", {"dry_run": True})
        self.assertEqual(status, 200)


def rebuild_db_with_different_ids():
    """Same people, but a new server: client ids are shuffled and one client is gone."""
    os.remove(DB)
    build_db()
    db = sqlite3.connect(DB)
    emails = [r[0] for r in db.execute("select email from client_traffics order by id")]
    db.execute("delete from client_traffics")
    db.execute("delete from sqlite_sequence where name='client_traffics'")
    for email in reversed(emails):
        if email == "user6":
            continue  # missing on the new server
        db.execute("insert into client_traffics(inbound_id,enable,email,up,down,total) values(?,?,?,?,?,0)",
                   (1 if email in ("user1", "user2", "user3") else 2, 1, email, 50000, 90000))
    db.commit()
    db.close()


class BackupTest(PanelTest):
    def seed(self):
        self.c.post("/api/inbounds/set", {"ids": [2], "factor": "2"})
        self.c.post("/api/clients/set", {"items": [{"email": "user1", "inbound_id": 1}], "factor": "3"})
        self.c.post("/api/clients/set", {"items": [{"email": "user5", "inbound_id": 2}], "factor": "5"})

    def effective(self):
        _, lst = self.c.get("/api/clients?size=100")
        return {i["email"]: (i["factor"], i["source"]) for i in lst["items"]}

    def test_create_list_download_delete(self):
        self.seed()
        status, made = self.c.post("/api/backups/create", {})
        self.assertEqual(status, 200, made)
        self.assertTrue(made["path"].startswith(os.environ["XFP_BACKUP_DIR"]))
        self.assertEqual(oct(os.stat(made["path"]).st_mode & 0o777), "0o600")
        _, listing = self.c.get("/api/backups")
        self.assertEqual(listing["factor_dir"], os.environ["XFP_BACKUP_DIR"])
        self.assertIn(made["name"], [i["name"] for i in listing["items"]])
        status, blob, resp = self.c.call("GET", "/api/backups/download?kind=factor&name=" + made["name"])
        self.assertEqual(status, 200)
        self.assertIn("attachment", resp.getheader("Content-Disposition"))
        self.assertTrue(gzip.decompress(blob).startswith(b"SQLite format 3"))
        for bad in ("../../etc/passwd", "..%2f..%2fetc%2fpasswd", "nope.db.gz", "a/b.db"):
            self.assertIn(self.c.call("GET", "/api/backups/download?kind=factor&name=" + bad)[0], (400, 404))
        self.assertEqual(self.c.post("/api/backups/delete", {"name": "../x.db"})[0], 400)
        self.assertEqual(self.c.post("/api/backups/delete", {"name": made["name"]})[0], 200)
        self.assertEqual(self.c.call("GET", "/api/backups/download?kind=factor&name=" + made["name"])[0], 404)

    def test_backup_requires_login(self):
        anon = Client(self.port)
        self.assertEqual(anon.get("/api/backups")[0], 401)
        self.assertEqual(anon.call("GET", "/api/backups/download?name=x.db.gz")[0], 401)
        self.assertEqual(anon.call("POST", "/api/backups/upload", raw=b"abc")[0], 401)

    def test_restore_same_server_after_clear(self):
        self.seed()
        before = self.effective()
        _, made = self.c.post("/api/backups/create", {})
        self.c.post("/api/actions/clear-all")
        self.assertEqual([k for k, v in self.effective().items() if v[1] != "none"], [])
        status, res = self.c.post("/api/backups/restore", {"name": made["name"]})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["skipped_missing_clients"], 0)
        self.assertEqual(self.effective(), before)
        _, ov = self.c.get("/api/overview")
        self.assertEqual(ov["inbound_scopes_active"], 1)

    def test_restore_on_new_server_remaps_ids_and_rebases(self):
        self.seed()
        _, made = self.c.post("/api/backups/create", {})
        status, blob, _ = self.c.call("GET", "/api/backups/download?kind=factor&name=" + made["name"])
        rebuild_db_with_different_ids()  # a brand new server: no factor tables at all
        _, ov = self.c.get("/api/overview")
        self.assertFalse(ov["tables"])
        status, up = self.c.call("POST", "/api/backups/upload", raw=blob)[:2]
        self.assertEqual(status, 200, up)
        status, res = self.c.post("/api/backups/restore", {"name": up["name"]})
        self.assertEqual(status, 200, res)
        self.assertGreaterEqual(res["skipped_missing_clients"], 1)  # user6 does not exist there
        self.assertTrue(any("نادیده" in w for w in res["warnings"]))
        eff = self.effective()
        self.assertEqual(eff["user1"], ("3", "global_client"))
        self.assertEqual(eff["user5"], ("5", "global_client"))
        self.assertEqual(eff["user4"], ("2", "scope"))
        db = sqlite3.connect(DB)
        mismatched = db.execute("select count(*) from xui_factor_rule_clients rc join client_traffics c on c.id = rc.traffic_id "
                                "where c.email != rc.email or rc.last_up != c.up or rc.last_down != c.down").fetchone()[0]
        db.close()
        self.assertEqual(mismatched, 0)  # ids remapped by e-mail, baselines reset to current counters
        # after the move the factor really applies to NEW traffic only
        db = sqlite3.connect(DB)
        db.execute("update client_traffics set up = up + 100, down = down + 100 where email = 'user1'")
        db.commit()
        db.close()
        self.mgr.cli_strict("tick")
        db = sqlite3.connect(DB)
        up, = db.execute("select up from client_traffics where email = 'user1'").fetchone()
        db.close()
        self.assertEqual(up, 50000 + 100 * 3)

    def test_upload_rejects_garbage(self):
        for blob in (b"not a backup at all", gzip.compress(b"hello"), b""):
            status, data = self.c.call("POST", "/api/backups/upload", raw=blob)[:2]
            self.assertEqual(status, 400, data)
        listing = self.c.get("/api/backups")[1]
        self.assertEqual([i for i in listing["items"] if i["name"].startswith("uploaded")], [])
        leftovers = [f for f in os.listdir(os.environ["XFP_BACKUP_DIR"]) if f.startswith(".")]
        self.assertEqual(leftovers, [])

    def test_history_option_and_empty_state(self):
        status, data = self.c.post("/api/backups/create", {})
        self.assertEqual(status, 404)  # no factor tables yet
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        db = sqlite3.connect(DB)
        db.execute("update client_traffics set up = up + 10 where email='user1'")
        db.commit()
        db.close()
        self.mgr.cli_strict("tick")
        small = self.c.post("/api/backups/create", {"history": False})[1]
        big = self.c.post("/api/backups/create", {"history": True})[1]
        self.assertEqual(small["history"], False)
        self.assertGreater(big["tables"]["xui_factor_events"], small["tables"]["xui_factor_events"])

    def test_purge_leaves_a_safety_backup(self):
        self.seed()
        _, res = self.c.post("/api/actions/purge", {"confirm": "DELETE"})
        self.assertTrue(res["backup"].endswith("-pre-purge.db.gz"))
        self.assertTrue(os.path.isfile(res["backup"]))
        status, data = self.c.post("/api/backups/restore", {"name": os.path.basename(res["backup"])})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.effective()["user1"], ("3", "global_client"))

    def test_uninstall_endpoint(self):
        self.assertEqual(self.c.post("/api/actions/uninstall", {"mode": "web"})[0], 400)
        calls = []
        original = core.Manager.schedule_uninstall
        core.Manager.schedule_uninstall = lambda self, mode: calls.append(mode) or {"mode": mode, "scheduled": True}
        try:
            self.assertEqual(self.c.post("/api/actions/uninstall", {"mode": "all", "confirm": "DELETE"})[0], 200)
        finally:
            core.Manager.schedule_uninstall = original
        self.assertEqual(calls, ["all"])
        with self.assertRaises(core.FactorError):
            core.Manager().schedule_uninstall("bogus")

    def test_cli_backup_restore(self):
        from xfpanel import cli
        self.seed()
        self.assertEqual(cli.run(["backup"]), 0)
        self.c.post("/api/actions/clear-all")
        self.assertEqual(cli.run(["restore", "latest", "--yes"]), 0)
        self.assertEqual(self.effective()["user1"], ("3", "global_client"))


class OverlapTest(PanelTest):
    """Shared clients on one host can only use inbounds with the same effective factor."""

    def share_clients(self):
        db = sqlite3.connect(DB)
        db.execute("insert into client_inbounds values (1, 2, '', 0)")  # user1 is also on inbound 2
        db.commit()
        db.close()

    def test_second_scope_with_different_factor_is_refused(self):
        self.share_clients()
        self.assertEqual(self.c.post("/api/inbounds/set", {"ids": [1], "factor": "1.1"})[1]["ok"], 1)
        status, data = self.c.post("/api/inbounds/set", {"ids": [2], "factor": "1.2"})
        self.assertEqual((status, data["ok"], len(data["failed"])), (200, 0, 1))
        self.assertIn("ضریب ۱ پیش‌فرض", data["failed"][0]["error"])
        _, en = self.c.call("POST", "/api/inbounds/set", {"ids": [2], "factor": "1.2"}, headers={"X-Lang": "en"})[:2]
        self.assertIn("different effective factors", en["failed"][0]["error"])

    def test_unrelated_inbounds_are_allowed_and_nothing_flagged(self):
        self.assertEqual(self.c.post("/api/inbounds/set", {"ids": [1, 2], "factor": "1.5"})[1]["ok"], 2)
        _, ib = self.c.get("/api/inbounds")
        rows = {i["id"]: i for i in ib["items"]}
        self.assertEqual((rows[1]["scope_clients"], rows[2]["scope_clients"]), (3, 4))

    def test_dashboard_ignores_deleted_clients(self):
        self.c.post("/api/inbounds/set", {"ids": [1], "factor": "1.5"})
        self.assertEqual(self.c.get("/api/overview")[1]["factored_clients"], 3)
        db = sqlite3.connect(DB)
        db.execute("delete from client_traffics where email='user1'")
        db.commit()
        db.close()
        self.mgr.reader.invalidate()
        self.assertEqual(self.c.get("/api/overview")[1]["factored_clients"], 2)

    def test_dashboard_recent_events_uses_a_bounded_tail(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        db = sqlite3.connect(DB)
        db.executemany("insert into xui_factor_events(rule_id,event_type,message,created_at) values (1,'traffic_applied','traffic id 1 inbound 1 email user1 extra_up=1 extra_down=1',strftime('%s','now'))", [()] * 600)
        db.execute("insert into xui_factor_events(rule_id,event_type,message,created_at) values (1,'rule_enabled','recent rule event',strftime('%s','now'))")
        db.commit()
        db.close()
        self.mgr.reader.invalidate()
        _, data = self.c.get("/api/overview")
        self.assertEqual(len(data["recent_events"]), 1)
        self.assertEqual(data["recent_events"][0]["type"], "rule_enabled")

    def test_prune_repeated_events(self):
        self.c.post("/api/clients/set", {"items": [{"email": "user1"}], "factor": "2"})
        db = sqlite3.connect(DB)
        db.executemany("insert into xui_factor_events(rule_id,event_type,message,created_at) values (1,'scope_auto_enroll_skipped','x',1)", [()] * 45000)
        db.commit()
        keep = db.execute("select count(*) from xui_factor_events where event_type!='scope_auto_enroll_skipped'").fetchone()[0]
        db.close()
        status, res = self.c.post("/api/actions/prune-events")
        self.assertEqual((status, res["deleted"]), (200, 45000))
        db = sqlite3.connect(DB)
        left = db.execute("select count(*) from xui_factor_events").fetchone()[0]
        db.close()
        self.assertEqual(left, keep)  # real events untouched
        self.assertEqual(self.c.post("/api/actions/prune-events")[1]["deleted"], 0)

    def test_prune_refuses_other_types(self):
        with self.assertRaises(core.FactorError):
            self.mgr.prune_events("traffic_applied")


class UpdateAndLanguageTest(PanelTest):
    def setUp(self):
        super().setUp()
        from xfpanel import update
        self.update = update
        self.update.CHECKER = update.Checker()  # fresh cache for every test
        server.update.CHECKER = self.update.CHECKER
        os.environ["XFP_REPO"] = "acme/panel"
        self._fetch = update.fetch_json

    def tearDown(self):
        self.update.fetch_json = self._fetch
        os.environ.pop("XFP_REPO", None)

    def test_version_ordering(self):
        u = self.update
        self.assertTrue(u.is_newer("v1.10.0", "1.9.9"))
        self.assertTrue(u.is_newer("1.2.0", "1.2.0-beta"))      # a release beats its pre-release
        self.assertFalse(u.is_newer("1.2.0-beta", "1.2.0"))
        self.assertFalse(u.is_newer("1.1.0", "1.1.0"))
        self.assertFalse(u.is_newer("garbage", "1.0.0"))
        for bad in ("", "v1", "1.2", "1.2.3; rm -rf /", "../1.2.3", "v1.2.3 "):
            self.assertFalse(u.valid_tag(bad), bad)

    def test_check_reports_newer_release(self):
        self.update.fetch_json = lambda url: {"tag_name": "v9.0.0", "html_url": "https://github.com/acme/panel/releases/tag/v9.0.0", "body": "notes"}
        _, info = self.c.get("/api/update/check")
        self.assertEqual((info["newer"], info["tag"], info["latest"], info["error"]), (True, "v9.0.0", "9.0.0", ""))
        self.assertEqual(info["current"], __import__("xfpanel").__version__)

    def test_check_up_to_date_and_cache(self):
        calls = []
        def fake(url):
            calls.append(url)
            return {"tag_name": "v%s" % __import__("xfpanel").__version__, "html_url": "", "body": ""}
        self.update.fetch_json = fake
        self.assertFalse(self.c.get("/api/update/check")[1]["newer"])
        self.c.get("/api/update/check")
        self.assertEqual(len(calls), 1)  # second call came from the cache: no extra network use

    def test_tags_fallback_when_no_release(self):
        def fake(url):
            if url.endswith("/releases/latest"):
                return None
            return [{"name": "v1.2.0"}, {"name": "v1.10.0"}, {"name": "nightly"}, {"name": "v1.9.9"}]
        self.update.fetch_json = fake
        _, info = self.c.get("/api/update/check")
        self.assertEqual(info["tag"], "v1.10.0")

    def test_not_configured_and_network_errors_are_reported_not_raised(self):
        os.environ["XFP_REPO"] = "OWNER/REPO"
        self.update.CHECKER = server.update.CHECKER = self.update.Checker()
        _, info = self.c.get("/api/update/check")
        self.assertFalse(info["configured"])
        self.assertTrue(info["error"])
        os.environ["XFP_REPO"] = "acme/panel"
        def boom(url):
            raise core.FactorError("Could not reach GitHub")
        self.update.fetch_json = boom
        self.update.CHECKER = server.update.CHECKER = self.update.Checker()
        _, info = self.c.get("/api/update/check")
        self.assertEqual((info["newer"], bool(info["error"])), (False, True))

    def test_apply_validates_and_spawns(self):
        self.assertEqual(self.c.post("/api/update/apply", {"tag": "v9.0.0"})[0], 400)  # no confirmation
        self.assertEqual(self.c.post("/api/update/apply", {"confirm": True, "tag": "v1; reboot"})[0], 400)
        spawned = []
        original = core.Manager._spawn_manager
        core.Manager._spawn_manager = lambda self, args, unit: spawned.append((args, unit))
        try:
            status, data = self.c.post("/api/update/apply", {"confirm": True, "tag": "v9.0.0"})
        finally:
            core.Manager._spawn_manager = original
        self.assertEqual((status, data["scheduled"]), (200, True))
        self.assertEqual(spawned[0][0], ["update", "--yes", "--tag", "v9.0.0", "--delay", "3"])

    def test_update_endpoints_need_login(self):
        anon = Client(self.port)
        self.assertEqual(anon.get("/api/update/check")[0], 401)
        self.assertEqual(anon.post("/api/update/apply", {"confirm": True, "tag": "v9.0.0"})[0], 401)

    def test_server_messages_follow_x_lang(self):
        _, fa = self.c.call("POST", "/api/clients/set", {"items": [], "factor": "2"})[:2]
        _, en = self.c.call("POST", "/api/clients/set", {"items": [], "factor": "2"}, headers={"X-Lang": "en"})[:2]
        self.assertIn("هیچ", fa["error"])
        self.assertEqual(en["error"], "No items were selected.")
        _, bad = self.c.call("POST", "/api/clients/set", {"items": [{"email": "ghost"}], "factor": "2"}, headers={"X-Lang": "en"})[:2]
        self.assertIn("No client with e-mail", bad["failed"][0]["error"])
        status, bad = self.c.call("POST", "/api/clients/set", {"items": [{"email": "user1"}], "factor": "0.5"}, headers={"X-Lang": "en"})[:2]
        self.assertEqual(status, 400)
        self.assertEqual(bad["error"], "The factor must be greater than or equal to 1.")

    def test_cli_defaults_to_english(self):
        from xfpanel import i18n
        i18n.set_lang(None)
        self.assertEqual(i18n.tr("هیچ موردی انتخاب نشده است."), "No items were selected.")
        i18n.set_lang("fa")
        self.assertEqual(i18n.tr("هیچ موردی انتخاب نشده است."), "هیچ موردی انتخاب نشده است.")
        i18n.set_lang(None)

    def test_every_translation_key_exists(self):
        """Each tr('…') in the code needs an English entry, and the table has no dead keys."""
        import ast
        from xfpanel.messages_en import EN
        base = os.path.join(os.path.dirname(HERE), "xfpanel")
        used = set()
        for name in os.listdir(base):
            if not name.endswith(".py") or name in ("messages_en.py", "i18n.py"):
                continue
            with open(os.path.join(base, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr" and node.args \
                        and isinstance(node.args[0], ast.Constant):
                    used.add(node.args[0].value)
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "_ERROR_HINTS":
                    used.update(t.elts[1].value for t in node.value.elts)
        self.assertEqual(sorted(used - set(EN)), [])
        self.assertEqual(sorted(set(EN) - used), [])
        self.assertTrue(all(v.strip() and not any("\u0600" <= ch <= "\u06ff" for ch in v) for v in EN.values()))


class UnitTests(unittest.TestCase):
    def test_parse_factor(self):
        self.assertEqual(core.parse_factor("1,5"), "1,5".replace(",", "."))
        self.assertEqual(core.parse_factor(2), "2")
        with self.assertRaises(core.FactorError):
            core.parse_factor(True)

    def test_ppm(self):
        self.assertEqual(core.ppm_to_str(1500000), "1.5")
        self.assertEqual(core.ppm_to_str(2000000), "2")
        self.assertEqual(core.ppm_to_str(1000001), "1.000001")

    def test_session_expiry(self):
        token = auth.make_session("k", "u", 10, now=1000)
        self.assertEqual(auth.read_session("k", token, now=1005), "u")
        self.assertIsNone(auth.read_session("k", token, now=1011))
        self.assertIsNone(auth.read_session("k", token[:-1] + "0"))


if __name__ == "__main__":
    unittest.main()


def load_tests(loader, standard_tests, pattern):
    """Run each concrete test exactly once despite fixture-sharing subclasses."""
    suite = unittest.TestSuite()
    classes = (PanelTest, BackupTest, OverlapTest, UpdateAndLanguageTest, UnitTests)
    for cls in classes:
        names = [name for name in cls.__dict__ if name.startswith("test_")]
        suite.addTests(cls(name) for name in sorted(names))
    return suite
