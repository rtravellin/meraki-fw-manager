import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server
import collector
import verify

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PureHelperTests(unittest.TestCase):
    def test_clamp(self):
        self.assertEqual(server._clamp(5, 1, 10, 3), 5)
        self.assertEqual(server._clamp(0, 1, 10, 3), 1)     # below floor
        self.assertEqual(server._clamp(20, 1, 10, 3), 10)   # above ceiling
        self.assertEqual(server._clamp(None, 1, 10, 3), 3)  # missing -> default
        self.assertEqual(server._clamp("x", 1, 10, 3), 3)   # bad -> default

    def test_execute_path_lock(self):
        rx = server.EXECUTE_PATH_RE
        self.assertTrue(rx.match("/networks/L_123/firmwareUpgrades"))
        self.assertFalse(rx.match("/organizations/1/admins"))
        self.assertFalse(rx.match("/networks/L_1/firmwareUpgrades/rollbacks"))
        self.assertFalse(rx.match("/networks//firmwareUpgrades"))
        self.assertFalse(rx.match("/networks/L_1/firmwareUpgrades?x=1"))


class ServerIntegrationTests(unittest.TestCase):
    """Boots the real Handler in demo mode. Every path exercised here is
    local (snapshot on disk, demo live feed, seeded job) — no Dashboard calls."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        subprocess.run([sys.executable, os.path.join(REPO, "docs", "demo_data.py"), cls.tmp],
                       cwd=REPO, check=True, capture_output=True)
        collector.DATA_DIR = cls.tmp
        collector.SNAPSHOT_PATH = os.path.join(cls.tmp, "snapshot.json")
        verify.DATA_DIR = cls.tmp
        verify.VERIFY_DIR = os.path.join(cls.tmp, "verify")
        server._DEMO = True
        server.ALLOW_WRITES = False
        server._seed_demo_job()
        cls.httpd = HTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, host=None, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = dict(headers or {})
        if host is not None:
            h["Host"] = host
        conn.request(method, path, body=body, headers=h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, data

    # ---- demo endpoints serve real-shaped data ----
    def test_root_serves_ui(self):
        self.assertEqual(self.req("GET", "/")[0], 200)

    def test_config(self):
        status, data = self.req("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertIn("writeMode", json.loads(data))

    def test_snapshot(self):
        status, data = self.req("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["org"]["name"], "Example Fleet")

    def test_orgs_lists_and_selects(self):
        status, data = self.req("GET", "/api/orgs")
        self.assertEqual(status, 200)
        d = json.loads(data)
        self.assertEqual(len(d["orgs"]), 1)
        self.assertEqual(d["orgs"][0]["name"], "Example Fleet")
        self.assertEqual(d["selected"], d["orgs"][0]["id"])
        oid = d["orgs"][0]["id"]
        hdr = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}
        ok = self.req("POST", "/api/org", headers=hdr, body=json.dumps({"orgId": oid}))
        self.assertEqual(ok[0], 200)
        self.assertTrue(json.loads(ok[1])["ok"])
        bad = self.req("POST", "/api/org", headers=hdr, body=json.dumps({"orgId": "999999"}))
        self.assertEqual(bad[0], 400)

    def test_history_live_demo(self):
        status, data = self.req("GET", "/api/history/live")
        self.assertEqual(status, 200)
        self.assertIn("summary", json.loads(data))

    def test_verify_auto_lists_seeded_job(self):
        status, data = self.req("GET", "/api/verify/auto")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(json.loads(data)), 1)

    # ---- guards ----
    def test_non_loopback_host_rejected(self):
        self.assertEqual(self.req("GET", "/api/snapshot", host="evil.example.com")[0], 403)

    def test_cross_site_post_rejected(self):
        self.assertEqual(
            self.req("POST", "/api/refresh", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_cross_origin_post_rejected(self):
        self.assertEqual(
            self.req("POST", "/api/refresh", headers={"Origin": "https://evil.example.com"})[0], 403)

    def test_same_origin_post_allowed(self):
        body = json.dumps({"product": "switch", "targetVersionId": "x",
                           "targetVersionName": "MS 18.1.8",
                           "waves": [{"name": "W", "time": "2026-09-04T04:00", "networkIds": []}]})
        status, _ = self.req("POST", "/api/plan",
                             headers={"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                             body=body)
        self.assertEqual(status, 200)

    # ---- write gating ----
    def test_execute_gated_when_writes_off(self):
        body = json.dumps({"calls": [{"path": "/networks/L_1/firmwareUpgrades", "body": {}}]})
        status, _ = self.req("POST", "/api/execute",
                             headers={"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                             body=body)
        self.assertEqual(status, 403)

    def test_rollback_gated_when_writes_off(self):
        body = json.dumps({"networkId": "L_1", "product": "switch", "toVersionId": "1", "reason": "t"})
        status, _ = self.req("POST", "/api/rollback",
                             headers={"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                             body=body)
        self.assertEqual(status, 403)

    def test_execute_refuses_non_firmware_path_even_with_writes_on(self):
        server.ALLOW_WRITES = True
        try:
            body = json.dumps({"calls": [{"path": "/organizations/1/admins", "body": {}}]})
            status, data = self.req(
                "POST", "/api/execute",
                headers={"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                body=body)
            self.assertEqual(status, 200)
            result = json.loads(data)["results"][0]
            self.assertFalse(result["ok"])
            self.assertIn("refused", result["error"])
        finally:
            server.ALLOW_WRITES = False


if __name__ == "__main__":
    unittest.main()
