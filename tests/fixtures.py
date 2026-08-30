"""Synthetic builders for the test suite. No network, no real Meraki data.

The shapes here mirror what collector._network_row and verify.capture_network
produce, so the pure logic under test sees exactly what it sees in production.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collector  # noqa: E402


# ---- fleet / snapshot shapes (as produced by collector._network_row) ----

def version(short, rel="stable", date="2026-06-01T00:00:00Z", vid=None):
    return {
        "shortName": short, "firmware": short.lower().replace(" ", "-"),
        "releaseType": rel, "releaseDate": date,
        "id": vid or short.replace(" ", "").replace(".", ""),
    }


def product(label, current, available=(), next_upgrade=None, last_upgrade=None,
            upgrade_avail=False):
    available = list(available)
    return {
        "label": label, "current": current,
        "currentReleaseDate": "2026-01-01T00:00:00Z", "currentReleaseType": "stable",
        "availableStable": [v["shortName"] for v in available if v["releaseType"] == "stable"],
        "availableVersions": available,
        "nextUpgrade": next_upgrade or {}, "lastUpgrade": last_upgrade or {},
        "isUpgradeAvailable": upgrade_avail,
    }


def network(nid, name, products, tz="Europe/London", fwtz=None, bound=True,
            cfgtpl="L_TPL1", window=None):
    return {
        "id": nid, "name": name, "tags": ["managed"], "timeZone": tz,
        "productTypes": list(products.keys()), "bound": bound,
        "configTemplateId": cfgtpl if bound else None, "url": "",
        "fwTimezone": tz if fwtz is None else fwtz,
        "upgradeWindow": window or {"dayOfWeek": "Fri", "hourOfDay": "4:00"},
        "products": products, "fwError": None,
    }


def snapshot(networks, devices=None, org=None, history=None):
    snap = {
        "fetchedAt": "2026-09-01T00:00:00Z",
        "org": org or {"id": "111", "name": "TestOrg"},
        "networks": networks, "devices": devices or [],
        "statuses": {}, "history": history or [],
    }
    snap["summary"] = collector._summarize(snap)
    snap["advisories"] = collector._advisories(snap)
    return snap


# ---- capture shapes (as produced by verify.capture_network) ----

def cap_device(serial, name=None, model="MS150-24", firmware="switch-18-1-7",
               status="online", cell=False):
    return {"serial": serial, "name": name or serial, "model": model,
            "firmware": firmware, "status": status, "usingCellularFailover": cell}


def cap_port(pid, status="Connected", speed="1 Gbps", duplex="full", poe=True,
             errors=None, warnings=None):
    return {"portId": str(pid), "status": status, "speed": speed, "duplex": duplex,
            "poe": {"isAllocated": poe}, "errors": errors or [], "warnings": warnings or []}


def cap_uplink(serial, interfaces):
    return {"networkId": "N1", "serial": serial, "model": "MX85",
            "uplinks": [{"interface": i, "status": s, "ip": "198.51.100.1"} for i, s in interfaces]}


def cap_client(mac, desc=None, status="Online", wired=True, switchport="3",
               keywords=None, recent="SW1"):
    return {"id": "c" + mac, "mac": mac, "description": desc, "manufacturer": "X",
            "ip": "192.0.2.11", "vlan": 10, "status": status, "wired": wired,
            "switchport": switchport, "recentDeviceName": recent, "lastSeen": "2026",
            "keywords": keywords or []}


def cap_stack(sid, members):
    return {"id": sid, "name": "stack", "serials": [s for s, _ in members],
            "members": [{"serial": s, "role": r} for s, r in members]}


def capture(nid="N1", name="Net1", devices=None, uplinks=None, ports=None,
            stacks=None, clients=None):
    return {"networkId": nid, "networkName": name, "capturedAt": "2026-09-01T00:00:00Z",
            "devices": devices or [], "uplinks": uplinks or [], "ports": ports or {},
            "stacks": stacks or [], "clients": clients or []}
