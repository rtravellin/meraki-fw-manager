import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import planner
from tests import fixtures as fx

TARGET = fx.version("MS 18.1.8", vid="MS1818")


def snap():
    nets = [
        fx.network("N1", "Site A", {"switch": fx.product("MS", "MS 18.1.7")}, tz="Europe/London"),
        fx.network("N2", "Site B", {"switch": fx.product("MS", "MS 18.1.6")}, tz="GMT"),
        fx.network("N3", "Site C", {"switch": fx.product(
            "MS", "MS 18.1.7",
            next_upgrade={"time": "2026-09-11T20:00:00Z", "toVersion": {"shortName": "MS 18.1.8"}})},
            tz="Asia/Tokyo", fwtz="Europe/London"),
        fx.network("N4", "Site D", {"switch": fx.product("MS", "MS 18.1.8")}, tz="Australia/Sydney"),
    ]
    return fx.snapshot(nets)


def build(waves, notes=""):
    return planner.build_plan(snap(), {
        "product": "switch", "targetVersionId": "MS1818",
        "targetVersionName": "MS 18.1.8", "waves": waves, "notes": notes})


class PlannerTests(unittest.TestCase):
    def test_api_call_shape(self):
        p = build([{"name": "Canary", "time": "2026-09-04T04:00", "networkIds": ["N1"]}])
        row = p["waves"][0]["networks"][0]
        call = row["apiCall"]
        self.assertEqual(call["method"], "PUT")
        self.assertEqual(call["path"], "/networks/N1/firmwareUpgrades")
        nu = call["body"]["products"]["switch"]["nextUpgrade"]
        self.assertEqual(nu["time"], "2026-09-04T04:00:00")
        self.assertEqual(nu["toVersion"]["id"], "MS1818")
        self.assertEqual(call["body"]["timezone"], "Europe/London")

    def test_already_on_target_warns(self):
        p = build([{"name": "W", "time": "2026-09-04T04:00", "networkIds": ["N4"]}])
        self.assertTrue(any("already on MS 18.1.8" in w for w in p["warnings"]))

    def test_gmt_timezone_warns(self):
        p = build([{"name": "W", "time": "2026-09-04T04:00", "networkIds": ["N2"]}])
        self.assertTrue(any("fire at GMT" in w for w in p["warnings"]))

    def test_window_tz_mismatch_warns(self):
        p = build([{"name": "W", "time": "2026-09-04T04:00", "networkIds": ["N3"]}])
        self.assertTrue(any("firmware timezone" in w for w in p["warnings"]))

    def test_overwrite_scheduled_warns(self):
        p = build([{"name": "W", "time": "2026-09-04T04:00", "networkIds": ["N3"]}])
        self.assertTrue(any("already has an upgrade scheduled" in w for w in p["warnings"]))

    def test_unknown_network_skipped(self):
        p = build([{"name": "W", "time": "2026-09-04T04:00", "networkIds": ["ZZZ"]}])
        self.assertTrue(any("Unknown network id ZZZ" in w for w in p["warnings"]))
        self.assertEqual(p["waves"][0]["networks"], [])

    def test_duplicate_network_kept_once(self):
        p = build([
            {"name": "W1", "time": "2026-09-04T04:00", "networkIds": ["N1"]},
            {"name": "W2", "time": "2026-09-11T04:00", "networkIds": ["N1"]},
        ])
        self.assertTrue(any("more than one wave" in w for w in p["warnings"]))
        placed = [r["networkId"] for wv in p["waves"] for r in wv["networks"]]
        self.assertEqual(placed.count("N1"), 1)

    def test_unassigned_networks(self):
        p = build([{"name": "W", "time": "2026-09-04T04:00", "networkIds": ["N1"]}])
        self.assertEqual(set(p["unassignedNetworks"]), {"Site B", "Site C", "Site D"})

    def test_runbook_has_all_phases(self):
        p = build([{"name": "Canary", "time": "2026-09-04T04:00", "networkIds": ["N1"]}])
        md = p["runbookMd"]
        for phase in ("Phase 0", "Phase 1", "Phase 2", "Phase 3"):
            self.assertIn(phase, md)
        self.assertIn("MS 18.1.8", md)

    def test_script_is_hardened(self):
        p = build([{"name": "Canary", "time": "2026-09-04T04:00", "networkIds": ["N1"]}])
        s = p["script"]
        self.assertIn("--proto-redir", s)
        self.assertIn("--location-trusted", s)
        self.assertIn("put '/networks/N1/firmwareUpgrades'", s)
        self.assertTrue(s.startswith("#!/bin/sh"))

    def test_to_iso_local(self):
        self.assertEqual(planner._to_iso_local("2026-09-04T04:00"), "2026-09-04T04:00:00")
        self.assertEqual(planner._to_iso_local("2026-09-04T04:00:30"), "2026-09-04T04:00:30")


if __name__ == "__main__":
    unittest.main()
