import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collector
from tests import fixtures as fx


def fleet():
    a = fx.network("A", "Site A", {
        "switch": fx.product("MS", "MS 18.1.7"),
        "wireless": fx.product("MR", "MR 31.1.8"),
    }, tz="GMT")                                            # -> gmt-timezone
    b = fx.network("B", "Site B", {
        "switch": fx.product("MS", "MS 18.1.6",
                             available=[fx.version("MS 18.1.8", date="2026-07-01T00:00:00Z")],
                             upgrade_avail=True),            # -> behind + drift
    }, tz="Europe/London", fwtz="Australia/Sydney")                  # -> window-tz
    c = fx.network("C", "Site C", {
        "switch": fx.product("MS", "MS 18.1.7"),
    }, tz="Asia/Tokyo", bound=False)                         # -> unbound
    return fx.snapshot([a, b, c])


class SummarizeTests(unittest.TestCase):
    def test_version_spread_and_targets(self):
        s = fleet()["summary"]
        sw = s["products"]["switch"]
        self.assertEqual(sw["versions"], {"MS 18.1.7": 2, "MS 18.1.6": 1})
        self.assertEqual(sw["networksWithUpgradeAvailable"], 1)
        self.assertEqual(sw["scheduled"], 0)
        self.assertIn("MS 18.1.8", sw["targets"])
        self.assertEqual(s["networkCount"], 3)
        self.assertEqual(s["boundCount"], 2)

    def test_templates_counted(self):
        s = fleet()["summary"]
        self.assertEqual(s["templates"], {"L_TPL1": 2})


class AdvisoryTests(unittest.TestCase):
    def kinds(self):
        return {a["kind"] for a in fleet()["advisories"]}

    def test_all_expected_kinds_present(self):
        for kind in ("drift", "gmt-timezone", "window-tz", "unbound", "behind", "idle"):
            self.assertIn(kind, self.kinds())

    def test_behind_is_honest_about_recommended(self):
        adv = [a for a in fleet()["advisories"] if a["kind"] == "behind"][0]
        self.assertIn("recommended", adv["text"])
        self.assertIn("Site B", adv["networks"])

    def test_uniform_fleet_has_no_drift(self):
        n = [fx.network("X", "S", {"switch": fx.product("MS", "MS 18.1.7")}),
             fx.network("Y", "S", {"switch": fx.product("MS", "MS 18.1.7")})]
        kinds = {a["kind"] for a in fx.snapshot(n)["advisories"]}
        self.assertNotIn("drift", kinds)


class NetworkRowTests(unittest.TestCase):
    def test_shaping_and_stable_filter(self):
        n = {"id": "N1", "name": "Site", "tags": ["t"], "timeZone": "Europe/London",
             "productTypes": ["switch"], "isBoundToConfigTemplate": True,
             "configTemplateId": "TPL", "url": "http://x"}
        fw = {"timezone": "Europe/London",
              "upgradeWindow": {"dayOfWeek": "Fri", "hourOfDay": "4:00"},
              "products": {"switch": {
                  "currentVersion": {"shortName": "MS 18.1.7", "releaseType": "stable"},
                  "availableVersions": [
                      {"shortName": "MS 18.1.8", "releaseType": "stable"},
                      {"shortName": "MS 18.2.0", "releaseType": "beta"}],
                  "isUpgradeAvailable": True}}}
        row = collector._network_row(n, fw)
        self.assertTrue(row["bound"])
        p = row["products"]["switch"]
        self.assertEqual(p["label"], "MS")
        self.assertEqual(p["current"], "MS 18.1.7")
        self.assertEqual(p["availableStable"], ["MS 18.1.8"])   # beta filtered out
        self.assertTrue(p["isUpgradeAvailable"])


class StubClient:
    def __init__(self, orgs, networks, devices, statuses, history, fw):
        self._orgs, self._nets, self._devs = orgs, networks, devices
        self._statuses, self._history, self._fw = statuses, history, fw

    def get(self, path):
        if path == "/organizations":
            return self._orgs
        if path.endswith("/devices/statuses/overview"):
            return self._statuses
        if path.endswith("/firmwareUpgrades"):
            return self._fw[path.split("/")[2]]
        raise KeyError(path)

    def get_paginated(self, path, per_page=1000):
        if path.endswith("/networks"):
            return self._nets
        if path.endswith("/devices"):
            return self._devs
        if "byDevice" in path:
            return self._history
        return []


class ResolveOrgTests(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("MERAKI_ORG_ID", None)

    def tearDown(self):
        if self._saved is not None:
            os.environ["MERAKI_ORG_ID"] = self._saved
        else:
            os.environ.pop("MERAKI_ORG_ID", None)

    def test_env_var_wins(self):
        os.environ["MERAKI_ORG_ID"] = "999"
        self.assertEqual(collector.resolve_org_id(StubClient([], [], [], {}, [], {})), "999")

    def test_single_org_autodetected(self):
        c = StubClient([{"id": "1", "name": "Only"}], [], [], {}, [], {})
        self.assertEqual(collector.resolve_org_id(c), "1")

    def test_multi_org_raises(self):
        c = StubClient([{"id": "1", "name": "A"}, {"id": "2", "name": "B"}], [], [], {}, [], {})
        with self.assertRaises(RuntimeError):
            collector.resolve_org_id(c)

    def test_list_orgs(self):
        c = StubClient([{"id": 1, "name": "A"}, {"id": "2"}], [], [], {}, [], {})
        self.assertEqual(collector.list_orgs(c),
                         [{"id": "1", "name": "A"}, {"id": "2", "name": "2"}])


class CollectTests(unittest.TestCase):
    def client(self):
        return StubClient(
            orgs=[{"id": "111", "name": "Example"}],
            networks=[{"id": "N1", "name": "Site", "tags": [], "timeZone": "Europe/London",
                       "productTypes": ["switch"], "isBoundToConfigTemplate": True,
                       "configTemplateId": "TPL", "url": ""}],
            devices=[{"serial": "S1", "networkId": "N1", "model": "MS150"}],
            statuses={"counts": {}}, history=[],
            fw={"N1": {"timezone": "Europe/London", "upgradeWindow": {},
                       "products": {"switch": {"currentVersion": {"shortName": "MS 18.1.7"},
                                               "availableVersions": [], "isUpgradeAvailable": False}}}})

    def test_collect_builds_snapshot(self):
        snap = collector.collect(self.client(), "111")
        self.assertEqual(snap["org"]["name"], "Example")
        self.assertEqual(len(snap["networks"]), 1)
        self.assertIn("summary", snap)
        self.assertIn("advisories", snap)

    def test_collect_rejects_unknown_org(self):
        with self.assertRaises(RuntimeError):
            collector.collect(self.client(), "999")


if __name__ == "__main__":
    unittest.main()
