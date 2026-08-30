import os
import sys
import tempfile
import json
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import verify
from tests import fixtures as fx


def has(findings, area, substr, severity=None):
    for f in findings:
        if f["area"] == area and substr in f["what"] and (severity is None or f["severity"] == severity):
            return True
    return False


class DiffTests(unittest.TestCase):
    def base(self):
        dev = [fx.cap_device("S1", "SW1")]
        ports = {"S1": [fx.cap_port(1), fx.cap_port(2, status="Disconnected", speed="", duplex="", poe=False)]}
        upl = [fx.cap_uplink("MX1", [("wan1", "active"), ("wan2", "ready")])]
        cli = [fx.cap_client("aa:bb", "POS", switchport="3")]
        return fx.capture(devices=dev, ports=ports, uplinks=upl, clients=cli)

    def test_identical_is_pass(self):
        rep = verify.diff(self.base(), self.base())
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["counts"], {"critical": 0, "warn": 0, "info": 0})

    def test_firmware_change_is_info_only(self):
        pre = self.base()
        post = self.base()
        post["devices"][0]["firmware"] = "switch-18-2-1"
        rep = verify.diff(pre, post)
        self.assertEqual(rep["verdict"], "PASS")
        self.assertTrue(has(rep["findings"], "devices", "firmware", "info"))

    def test_device_offline_is_critical(self):
        pre, post = self.base(), self.base()
        post["devices"][0]["status"] = "offline"
        rep = verify.diff(pre, post)
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertTrue(has(rep["findings"], "devices", "status", "critical"))

    def test_device_missing_is_critical(self):
        pre, post = self.base(), self.base()
        post["devices"] = []
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "devices", "missing from post", "critical"))

    def test_cellular_failover_is_critical(self):
        pre, post = self.base(), self.base()
        post["devices"][0]["usingCellularFailover"] = True
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "uplinks", "cellular failover", "critical"))

    def test_uplink_degraded_is_critical(self):
        pre, post = self.base(), self.base()
        post["uplinks"] = [fx.cap_uplink("MX1", [("wan1", "active"), ("wan2", "failed")])]
        rep = verify.diff(pre, post)
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertTrue(has(rep["findings"], "uplinks", "wan2", "critical"))

    def test_uplink_improved_is_info(self):
        pre, post = self.base(), self.base()
        post["uplinks"] = [fx.cap_uplink("MX1", [("wan1", "active"), ("wan2", "active")])]
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "uplinks", "wan2", "info"))
        self.assertNotEqual(rep["verdict"], "FAIL")

    def test_port_link_down_is_critical(self):
        pre, post = self.base(), self.base()
        post["ports"]["S1"][0]["status"] = "Disconnected"
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "ports", "port 1 link", "critical"))

    def test_port_speed_change_is_warn(self):
        pre, post = self.base(), self.base()
        post["ports"]["S1"][0]["speed"] = "100 Mbps"
        rep = verify.diff(pre, post)
        self.assertEqual(rep["verdict"], "REVIEW")
        self.assertTrue(has(rep["findings"], "ports", "speed/duplex", "warn"))

    def test_poe_dropped_is_critical(self):
        pre, post = self.base(), self.base()
        post["ports"]["S1"][0]["poe"] = {"isAllocated": False}
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "ports", "PoE no longer allocated", "critical"))

    def test_new_port_error_is_warn(self):
        pre, post = self.base(), self.base()
        post["ports"]["S1"][0]["errors"] = ["PoE overload"]
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "ports", "new error", "warn"))

    def test_port_missing_is_critical(self):
        pre, post = self.base(), self.base()
        post["ports"]["S1"] = [fx.cap_port(2, status="Disconnected", speed="", duplex="", poe=False)]
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "ports", "port 1 missing", "critical"))

    def test_stack_member_left_is_critical(self):
        pre, post = self.base(), self.base()
        pre["stacks"] = [fx.cap_stack("st1", [("S1", "active"), ("S2", "member")])]
        post["stacks"] = [fx.cap_stack("st1", [("S1", "active")])]
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "stacks", "left stack", "critical"))

    def test_stack_missing_is_critical(self):
        pre, post = self.base(), self.base()
        pre["stacks"] = [fx.cap_stack("st1", [("S1", "active")])]
        post["stacks"] = []
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "stacks", "missing from post", "critical"))

    def test_keyword_client_absent_is_critical_and_tagged(self):
        pre, post = self.base(), self.base()
        pre["clients"] = [fx.cap_client("cam", "Back-Room", keywords=["verkada"])]
        post["clients"] = []
        rep = verify.diff(pre, post)
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertTrue(has(rep["findings"], "clients", "[verkada]", "critical"))

    def test_wired_client_absent_is_critical_wireless_is_warn(self):
        pre, post = self.base(), self.base()
        pre["clients"] = [fx.cap_client("w1", "WiredPOS", wired=True),
                          fx.cap_client("g1", "GuestPhone", wired=False, switchport=None)]
        post["clients"] = []
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "clients", "WiredPOS", "critical"))
        self.assertTrue(has(rep["findings"], "clients", "GuestPhone", "warn"))

    def test_client_moved_port_is_info(self):
        pre, post = self.base(), self.base()
        pre["clients"] = [fx.cap_client("aa", "POS", switchport="3")]
        post["clients"] = [fx.cap_client("aa", "POS", switchport="7")]
        rep = verify.diff(pre, post)
        self.assertTrue(has(rep["findings"], "clients", "moved port", "info"))

    def test_offline_pre_client_is_ignored(self):
        pre, post = self.base(), self.base()
        pre["clients"] = [fx.cap_client("z", "WasOffline", status="Offline")]
        post["clients"] = []
        rep = verify.diff(pre, post)
        self.assertFalse(has(rep["findings"], "clients", "WasOffline"))

    def test_mismatched_networks_raise(self):
        pre = fx.capture(nid="N1")
        post = fx.capture(nid="N2")
        with self.assertRaises(ValueError):
            verify.diff(pre, post)

    def test_findings_sorted_critical_first(self):
        pre, post = self.base(), self.base()
        post["ports"]["S1"][0]["speed"] = "100 Mbps"       # warn
        post["devices"][0]["status"] = "offline"           # critical
        rep = verify.diff(pre, post)
        self.assertEqual(rep["findings"][0]["severity"], "critical")


class UpgradeProgressTests(unittest.TestCase):
    def row(self, serial, status, time="2026-09-04T04:00:00Z"):
        return {"serial": serial, "name": serial,
                "upgrade": {"status": status, "time": time,
                            "fromVersion": {"shortName": "A"}, "toVersion": {"shortName": "B"}}}

    def test_all_completed_is_settled(self):
        s2n = {"S1": "N1", "S2": "N1"}
        rows = [self.row("S1", "Completed"), self.row("S2", "Completed")]
        settled, summ = verify.upgrade_progress(rows, s2n)
        self.assertTrue(settled)
        self.assertEqual(summ["buckets"]["completed"], 2)

    def test_one_in_progress_not_settled(self):
        s2n = {"S1": "N1", "S2": "N1"}
        rows = [self.row("S1", "Completed"), self.row("S2", "In progress")]
        settled, summ = verify.upgrade_progress(rows, s2n)
        self.assertFalse(settled)
        self.assertEqual(summ["buckets"]["inProgress"], 1)

    def test_empty_is_not_settled(self):
        settled, _ = verify.upgrade_progress([], {})
        self.assertFalse(settled)

    def test_failed_is_terminal(self):
        s2n = {"S1": "N1"}
        settled, summ = verify.upgrade_progress([self.row("S1", "Failed")], s2n)
        self.assertTrue(settled)
        self.assertEqual(summ["buckets"]["failed"], 1)

    def test_network_filter(self):
        s2n = {"S1": "N1", "S2": "N2"}
        rows = [self.row("S1", "Completed"), self.row("S2", "In progress")]
        settled, summ = verify.upgrade_progress(rows, s2n, network_ids=["N1"])
        self.assertTrue(settled)  # only N1's device considered
        self.assertEqual(len(summ["rows"]), 1)

    def test_since_filter_drops_old(self):
        s2n = {"S1": "N1"}
        rows = [self.row("S1", "In progress", time="2026-01-01T00:00:00Z")]
        settled, summ = verify.upgrade_progress(rows, s2n, since_iso="2026-09-01T00:00:00Z")
        self.assertFalse(settled)
        self.assertEqual(summ["buckets"]["inProgress"], 0)


class LoadCaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._orig = verify.VERIFY_DIR
        verify.VERIFY_DIR = self.tmp

    def tearDown(self):
        verify.VERIFY_DIR = self._orig

    def test_valid_roundtrip(self):
        cid = "L_123456/20260101T000000Z-pre"
        path = os.path.join(self.tmp, cid + ".json")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            json.dump({"networkId": "L_123456", "ok": True}, f)
        self.assertEqual(verify.load_capture(cid)["ok"], True)

    def test_path_traversal_rejected(self):
        for bad in ["../../etc/passwd", "L_1/../x", "L_1/20260101T000000Z-pre/../y",
                    "X_1/20260101T000000Z-pre", "L_1/bad name"]:
            with self.assertRaises(ValueError):
                verify.load_capture(bad)


if __name__ == "__main__":
    unittest.main()
