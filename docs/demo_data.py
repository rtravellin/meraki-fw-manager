"""Generate a fully synthetic demo dataset for screenshots and docs.

Nothing in the output derives from a real organization: fictional org, site
names, serials, MACs, IPs (TEST-NET ranges), and clients. Firmware version
strings are Meraki's own public release names.

Usage:
    python3 docs/demo_data.py /path/to/demo-data
    MFM_DATA_DIR=/path/to/demo-data MERAKI_API_KEY=demo PORT=8475 python3 server.py
"""

import copy
import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collector  # noqa: E402  (for _summarize/_advisories)

rng = random.Random(42)

ORG = {"id": "111111", "name": "Example Fleet"}
TEMPLATE_ID = "L_8880000000000000001"

SITES = [
    ("Site 101 Riverside", "Europe/London"), ("Site 102 Lakeview", "GMT"),
    ("Site 103 Harbor Point", "America/New_York"), ("Site 104 Cedar Falls", "Australia/Sydney"),
    ("Site 105 Old Town", "GMT"), ("Site 106 Midtown Crossing", "America/Chicago"),
    ("Site 107 Sunset Plaza", "Asia/Tokyo"), ("Site 108 Brookfield", "GMT"),
    ("Site 109 Union Square", "Europe/Berlin"), ("Site 110 Palm Court", "America/Los_Angeles"),
    ("Site 111 Granite Row", "Asia/Singapore"), ("Site 112 Willow Bend", "Europe/Madrid"),
]

VERSIONS = {
    "appliance": ("MX 19.1.11", "MX 26.1.7", "wired-19-1-11"),
    "switch": ("MS 18.1.7", "MS 18.1.7", "switch-18-1-7"),
    "wireless": ("MR 31.1.8", "MR 32.2.4", "wireless-31-1-8"),
    "camera": ("MV 7.1.1", "MV 7.3.2", "camera-7-1-1"),
}
LABELS = {"appliance": "MX", "switch": "MS", "wireless": "MR", "camera": "MV"}
MODELS = {"appliance": "MX85", "switch": "MS150-24MP-4X", "wireless": "CW9164I", "camera": "MV13"}


def serial():
    a = "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=4))
    b = "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=4))
    return f"Q2{a[:2]}-{a[2:]}{b[:2]}-{b[2:]}XX"


def stable_mac(*seed_parts):
    """Deterministic MAC so a client keeps its identity across captures."""
    h = hashlib.md5("|".join(seed_parts).encode()).digest()
    return "02:00:" + ":".join(f"{b:02x}" for b in h[:4])


def version_obj(short):
    return {"shortName": short, "firmware": short.lower().replace(" ", "-"),
            "id": str(rng.randrange(10000, 30000)), "releaseType": "stable",
            "releaseDate": "2026-06-01T00:00:00Z"}


def make_network(i, name, tz):
    nid = f"L_999000000000000{1000 + i}"
    bound = name != "Site 111 Granite Row"          # one unbound site
    products = {}
    for prod, (cur, stable, _fw) in VERSIONS.items():
        behind = cur != stable
        # Site 104 already runs the new camera firmware; 105 has one scheduled
        if prod == "camera" and name == "Site 104 Cedar Falls":
            cur, behind = stable, False
        next_up = {}
        if prod == "appliance" and name == "Site 105 Old Town":
            next_up = {"time": "2026-09-11T20:00:00Z", "toVersion": version_obj(stable)}
        products[prod] = {
            "label": LABELS[prod],
            "current": cur,
            "currentReleaseDate": "2026-01-15T00:00:00Z",
            "currentReleaseType": "stable",
            "availableStable": [stable] if behind else [],
            "availableVersions": ([version_obj(stable)] if behind else []),
            "nextUpgrade": next_up,
            "lastUpgrade": {"time": "2026-08-30T04:00:00Z",
                            "fromVersion": {"id": "17021", "shortName": "MS 18.1.6"},
                            "toVersion": {"id": "17022", "shortName": cur}}
                           if prod == "switch" else {},
            "isUpgradeAvailable": behind,
        }
    # one site's firmware-window timezone drifted from its network timezone
    fwtz = "America/New_York" if name == "Site 106 Midtown Crossing" else tz
    return {
        "id": nid, "name": name, "tags": ["managed"], "timeZone": tz,
        "productTypes": list(VERSIONS), "bound": bound,
        "configTemplateId": TEMPLATE_ID if bound else None, "url": "",
        "fwTimezone": fwtz, "upgradeWindow": {"dayOfWeek": "Fri", "hourOfDay": "4:00"},
        "products": products, "fwError": None,
    }


def make_devices(networks):
    devs = []
    for n in networks:
        num = n["name"].split()[1]
        for prod, count, tag in (("appliance", 1, "RTR"), ("switch", 2, "SWT"),
                                 ("wireless", 2, "AP"), ("camera", 2, "CAM")):
            for k in range(count):
                devs.append({"serial": serial(), "name": f"S{num}-{tag}-{k+1:02d}",
                             "model": MODELS[prod], "firmware": VERSIONS[prod][2],
                             "networkId": n["id"]})
    return devs


def make_history(devices):
    rows = []
    for d in devices:
        if d["model"].startswith("MS"):
            rows.append({"serial": d["serial"], "name": d["name"],
                         "deviceStatus": "Completed",
                         "upgrade": {"time": "2026-05-15T04:00:00Z", "status": "Completed",
                                     "upgradeBatchId": "888000000000001",
                                     "fromVersion": {"shortName": "MS 18.1.6"},
                                     "toVersion": {"shortName": "MS 18.1.7"}}})
            rows.append({"serial": d["serial"], "name": d["name"],
                         "deviceStatus": "Completed",
                         "upgrade": {"time": "2026-04-03T04:00:00Z", "status": "Completed",
                                     "upgradeBatchId": "888000000000000",
                                     "fromVersion": {"shortName": "MS 17.2.2"},
                                     "toVersion": {"shortName": "MS 18.1.6"}}})
    return rows


CLIENT_ROSTER = [
    ("Front-Door", "Verkada", ["verkada"]), ("Back-Room", "Verkada", ["verkada"]),
    ("Lobby-Cam", "Verkada", ["verkada"]),
    ("BrightSign-DEMO0161", "BrightSign", ["brightsign"]),
    ("BrightSign-DEMO0288", "BrightSign", ["brightsign"]),
    ("Workstation-1", "Dell", []), ("Workstation-2", "Dell", []),
    ("Admin-PC", "Dell", []), ("Printer-1", "HP", []),
    ("Speaker-Lobby", "Sonos", []), ("Tablet-1", "Apple", []),
]


def make_capture(net, devices, when, label, damaged=False):
    switches = [d for d in devices if d["networkId"] == net["id"] and d["model"].startswith("MS")]
    mx = [d for d in devices if d["networkId"] == net["id"] and d["model"].startswith("MX")]
    ports = {}
    for sw in switches:
        plist = []
        for pid in range(1, 25):
            connected = pid <= 14
            plist.append({"portId": str(pid), "enabled": True,
                          "status": "Connected" if connected else "Disconnected",
                          "isUplink": pid == 24, "speed": "1 Gbps" if connected else "",
                          "duplex": "full" if connected else "",
                          "errors": [], "warnings": [], "clientCount": 1 if connected else 0,
                          "powerUsageInWh": 6.0 if connected and pid <= 8 else 0.0,
                          "poe": {"isAllocated": connected and pid <= 8},
                          "spanningTree": {"statuses": []}, "usageInKb": {"total": 1200},
                          "trafficInKbps": {"total": 42.0}, "securePort": {"active": False}})
        ports[sw["serial"]] = plist
    clients = []
    for i, (desc, mfg, kws) in enumerate(CLIENT_ROSTER):
        clients.append({"id": f"k{i:04d}", "mac": stable_mac(net["id"], desc), "description": desc,
                        "manufacturer": mfg, "ip": f"192.0.2.{10 + i}", "vlan": 20,
                        "status": "Online", "wired": True, "switchport": str(3 + i),
                        "recentDeviceName": switches[0]["name"] if switches else "",
                        "lastSeen": when, "keywords": kws})
    cap = {
        "networkId": net["id"], "networkName": net["name"], "capturedAt": when,
        "devices": [{"serial": d["serial"], "name": d["name"], "model": d["model"],
                     "firmware": d["firmware"], "status": "online",
                     "usingCellularFailover": False}
                    for d in devices if d["networkId"] == net["id"]],
        "uplinks": [{"networkId": net["id"], "serial": mx[0]["serial"], "model": "MX85",
                     "lastReportedAt": when,
                     "uplinks": [{"interface": "wan1", "status": "active", "ip": "198.51.100.10"},
                                 {"interface": "wan2", "status": "ready", "ip": "203.0.113.22"}]}] if mx else [],
        "ports": ports,
        "stacks": [{"id": "888000000000777", "name": "Stack - 1",
                    "serials": [s["serial"] for s in switches],
                    "members": [{"serial": s["serial"], "name": s["name"],
                                 "model": s["model"], "role": r}
                                for s, r in zip(switches, ("active", "member"))]}] if len(switches) > 1 else [],
        "clients": clients,
    }
    if damaged:
        cap = copy.deepcopy(cap)
        for d in cap["devices"]:                      # the upgrade landed...
            if d["model"].startswith("MS"):
                d["firmware"] = "switch-18-2-1"
        sw0 = switches[0]["serial"]
        cap["ports"][sw0][4]["status"] = "Disconnected"      # port 5 went dark
        cap["ports"][sw0][4].update(speed="", duplex="")
        cap["ports"][sw0][4]["poe"] = {"isAllocated": False}
        cap["ports"][sw0][8]["speed"] = "100 Mbps"           # port 9 degraded
        cap["clients"] = [c for c in cap["clients"]          # a camera never came back
                          if c["description"] != "Back-Room"]
        cap["uplinks"][0]["uplinks"][1]["status"] = "failed"  # wan2 down
    return cap


def main(out):
    networks = [make_network(i, n, tz) for i, (n, tz) in enumerate(SITES)]
    devices = make_devices(networks)
    snapshot = {
        "fetchedAt": "2026-09-01T14:00:00Z",
        "org": ORG,
        "networks": networks,
        "devices": devices,
        "statuses": {"counts": {"byStatus": {"online": len(devices)}}},
        "history": make_history(devices),
    }
    snapshot["summary"] = collector._summarize(snapshot)
    snapshot["advisories"] = collector._advisories(snapshot)

    os.makedirs(out, exist_ok=True)
    json.dump(snapshot, open(os.path.join(out, "snapshot.json"), "w"))

    target = networks[2]  # Site 103 Harbor Point
    for net in networks[:6]:
        d = os.path.join(out, "verify", net["id"])
        os.makedirs(d, exist_ok=True)
        pre = make_capture(net, devices, "2026-09-01T06:00:00Z", "pre")
        pre["captureId"] = f"{net['id']}/20260901T060000Z-pre"
        pre["label"] = "pre"
        json.dump(pre, open(os.path.join(d, "20260901T060000Z-pre.json"), "w"))
    post = make_capture(target, devices, "2026-09-01T12:30:00Z", "post", damaged=True)
    post["captureId"] = f"{target['id']}/20260901T123000Z-post"
    post["label"] = "post"
    json.dump(post, open(os.path.join(
        out, "verify", target["id"], "20260901T123000Z-post.json"), "w"))
    pair = {"pre": f"{target['id']}/20260901T060000Z-pre",
            "post": f"{target['id']}/20260901T123000Z-post"}
    print(f"demo data written to {out}")
    print(f"diff pair: {pair['pre']} -> {pair['post']}")
    return pair


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo-data")
