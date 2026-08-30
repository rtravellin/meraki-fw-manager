"""Pre/post upgrade state capture and diff. All Meraki calls are GETs.

Captures, per site network:
- device inventory + status + firmware (proves the upgrade landed)
- MX uplink states (wan1/wan2, cellular failover)
- every switch port's status (link, speed/duplex, PoE, errors/warnings)
- switch stack membership
- clients seen in the last 24h, with online state and keyword tagging
  (Verkada, BrightSign, ... — KEYWORDS below)

Diff compares two captures of the same network and grades changes:
critical = something that must be fixed before calling the upgrade done.

CLI:
  python3 verify.py capture --net all --label pre
  python3 verify.py capture --net L_123456789012345678 --label post
  python3 verify.py list
  python3 verify.py diff <captureId-pre> <captureId-post>
Capture ids look like L_.../20260901T060000Z-pre.
"""

import argparse
import concurrent.futures
import datetime
import json
import os
import re
import sys

import collector

DATA_DIR = collector.DATA_DIR
VERIFY_DIR = os.path.join(DATA_DIR, "verify")


KEYWORDS = ["verkada", "brightsign"]

CLIENT_TIMESPAN = 86400  # look-back for the client roster (seconds)


def upgrade_progress(bydevice, serial_to_net, network_ids=None, since_iso=None):
    """Summarize firmware upgrade status for networks from an org byDevice
    payload (rows carry no networkId, so serial_to_net maps serial->networkId).

    Returns (settled, summary). settled = at least one relevant device reached a
    terminal state and none is still in progress — the cue for auto-verify to
    take its post capture. since_iso drops upgrades older than the watch start.
    """
    want = set(network_ids) if network_ids else None
    buckets = {"completed": 0, "inProgress": 0, "failed": 0, "other": 0}
    rows = []
    for r in (bydevice or []):
        nid = serial_to_net.get(r.get("serial"))
        if want is not None and nid not in want:
            continue
        up = r.get("upgrade") or {}
        t = up.get("time") or ""
        if since_iso and t and t < since_iso:
            continue
        status = (up.get("status") or r.get("deviceStatus") or "").strip()
        low = status.lower()
        if low == "completed":
            bucket = "completed"
        elif low in ("failed", "cancelled", "canceled", "skipped"):
            bucket = "failed"
        elif low in ("", "idle", "unknown", "nothing scheduled"):
            bucket = "other"
        else:
            bucket = "inProgress"
        buckets[bucket] += 1
        rows.append({
            "serial": r.get("serial"), "name": r.get("name"), "networkId": nid,
            "status": status or "—",
            "from": (up.get("fromVersion") or {}).get("shortName"),
            "to": (up.get("toVersion") or {}).get("shortName"),
            "time": t, "batch": up.get("upgradeBatchId"),
        })
    active = buckets["completed"] + buckets["inProgress"] + buckets["failed"]
    settled = active > 0 and buckets["inProgress"] == 0
    return settled, {"buckets": buckets, "rows": rows}


def _now_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _kw_hit(c):
    """c is a network-client record (an end device), not a MerakiClient."""
    hay = " ".join(
        str(c.get(f) or "")
        for f in ("description", "manufacturer", "os", "model", "notes", "deviceTypePrediction")
    ).lower()
    return [k for k in KEYWORDS if k in hay]


# ---------------------------------------------------------------- capture

def capture_network(client, net, org_devices, org_statuses, org_uplinks):
    nid = net["id"]
    devices = [d for d in org_devices if d.get("networkId") == nid]
    statuses = {s["serial"]: s for s in org_statuses if s.get("networkId") == nid}
    uplinks = [u for u in org_uplinks if u.get("networkId") == nid]

    switches = [d for d in devices if (d.get("model") or "").startswith(("MS", "C9"))]
    ports = {}
    for sw in switches:
        try:
            ports[sw["serial"]] = client.get(f"/devices/{sw['serial']}/switch/ports/statuses")
        except Exception as e:
            ports[sw["serial"]] = {"_error": str(e)}
    try:
        stacks = client.get(f"/networks/{nid}/switch/stacks")
    except Exception:
        stacks = []
    try:
        clients = client.get_paginated(f"/networks/{nid}/clients?timespan={CLIENT_TIMESPAN}")
    except Exception as e:
        clients = {"_error": str(e)}

    return {
        "networkId": nid,
        "networkName": net["name"],
        "capturedAt": collector.iso_now(),
        "devices": [
            {
                "serial": d["serial"], "name": d.get("name"), "model": d.get("model"),
                "firmware": d.get("firmware"),
                "status": statuses.get(d["serial"], {}).get("status"),
                "usingCellularFailover": statuses.get(d["serial"], {}).get("usingCellularFailover"),
            }
            for d in devices
        ],
        "uplinks": uplinks,
        "ports": ports,
        "stacks": stacks,
        "clients": [
            {
                "id": c.get("id"), "mac": c.get("mac"), "description": c.get("description"),
                "manufacturer": c.get("manufacturer"), "ip": c.get("ip"),
                "vlan": c.get("vlan"), "status": c.get("status"),
                "wired": c.get("ssid") in (None, ""),
                "switchport": c.get("switchport"),
                "recentDeviceName": c.get("recentDeviceName"),
                "lastSeen": c.get("lastSeen"),
                "keywords": _kw_hit(c),
            }
            for c in clients
        ] if isinstance(clients, list) else clients,
    }


def capture(client, network_ids, label):
    """network_ids: list of ids, or None for all. Returns list of capture ids."""
    snap = collector.load_snapshot()
    if snap is None:  # fresh install: build the org snapshot before the first capture
        snap = collector.collect(client, collector.resolve_org_id(client))
        collector.save_snapshot(snap)
    nets = [n for n in snap["networks"] if network_ids is None or n["id"] in network_ids]
    if not nets:
        raise ValueError("no matching networks")

    org = (snap.get("org") or {}).get("id")
    org_devices = client.get_paginated(f"/organizations/{org}/devices")
    org_statuses = client.get_paginated(f"/organizations/{org}/devices/statuses")
    org_uplinks = client.get_paginated(f"/organizations/{org}/appliance/uplink/statuses")

    stamp = _now_stamp()
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "", label or "capture") or "capture"
    ids = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = ex.map(
            lambda n: capture_network(client, n, org_devices, org_statuses, org_uplinks), nets
        )
        for cap in results:
            d = os.path.join(VERIFY_DIR, cap["networkId"])
            os.makedirs(d, exist_ok=True)
            cid = f"{cap['networkId']}/{stamp}-{safe_label}"
            cap["captureId"] = cid
            cap["label"] = safe_label
            with open(os.path.join(VERIFY_DIR, f"{cid}.json"), "w") as f:
                json.dump(cap, f)
            ids.append(cid)
    return ids


def list_captures():
    out = []
    if not os.path.isdir(VERIFY_DIR):
        return out
    for nid in sorted(os.listdir(VERIFY_DIR)):
        ndir = os.path.join(VERIFY_DIR, nid)
        if not os.path.isdir(ndir):
            continue
        for fn in sorted(os.listdir(ndir)):
            if fn.endswith(".json"):
                with open(os.path.join(ndir, fn)) as fh:
                    cap = json.load(fh)
                out.append({
                    "captureId": f"{nid}/{fn[:-5]}",
                    "networkId": nid,
                    "networkName": cap.get("networkName"),
                    "capturedAt": cap.get("capturedAt"),
                    "label": cap.get("label"),
                    "deviceCount": len(cap.get("devices", [])),
                    "clientCount": len(cap.get("clients", [])) if isinstance(cap.get("clients"), list) else None,
                })
    return out


def load_capture(capture_id):
    if not re.fullmatch(r"[LN]_\d+/[0-9TZ]+-[A-Za-z0-9_-]+", capture_id):
        raise ValueError(f"bad capture id: {capture_id}")
    with open(os.path.join(VERIFY_DIR, f"{capture_id}.json")) as f:
        return json.load(f)


# ---------------------------------------------------------------- diff

def _finding(sev, area, what, pre=None, post=None):
    return {"severity": sev, "area": area, "what": what, "pre": pre, "post": post}


def diff(pre, post):
    """Compare two captures of the same network. Returns a graded report."""
    if pre["networkId"] != post["networkId"]:
        raise ValueError("captures are from different networks")
    f = []

    # --- devices: presence, status, firmware
    pre_d = {d["serial"]: d for d in pre["devices"]}
    post_d = {d["serial"]: d for d in post["devices"]}
    for s, d in pre_d.items():
        if s not in post_d:
            f.append(_finding("critical", "devices", f"{d.get('name') or s} missing from post capture"))
            continue
        p = post_d[s]
        if d.get("status") != p.get("status"):
            sev = "critical" if p.get("status") in ("offline", "dormant") else \
                  "warn" if p.get("status") == "alerting" else "info"
            f.append(_finding(sev, "devices", f"{d.get('name') or s} status", d.get("status"), p.get("status")))
        if d.get("firmware") != p.get("firmware"):
            f.append(_finding("info", "devices", f"{d.get('name') or s} firmware (expected for upgrades)",
                              d.get("firmware"), p.get("firmware")))
        if not d.get("usingCellularFailover") and p.get("usingCellularFailover"):
            f.append(_finding("critical", "uplinks", f"{d.get('name') or s} is on cellular failover"))
    for s, p in post_d.items():
        if s not in pre_d:
            f.append(_finding("info", "devices", f"{p.get('name') or s} new in post capture"))

    # --- MX uplinks per interface
    def upl_map(cap):
        m = {}
        for u in cap.get("uplinks", []):
            for i in u.get("uplinks", []):
                m[(u["serial"], i["interface"])] = i.get("status")
        return m
    pre_u, post_u = upl_map(pre), upl_map(post)
    rank = {"active": 0, "ready": 1, "connecting": 2, "not connected": 3, "failed": 4}
    for key, st in pre_u.items():
        pst = post_u.get(key)
        if pst != st:
            worse = rank.get(pst or "failed", 4) > rank.get(st or "failed", 4)
            f.append(_finding("critical" if worse else "info", "uplinks",
                              f"MX {key[0]} {key[1]}", st, pst))

    # --- switch ports
    def port_map(cap):
        m = {}
        for serial, plist in (cap.get("ports") or {}).items():
            if isinstance(plist, list):
                for p in plist:
                    m[(serial, p["portId"])] = p
        return m
    pre_p, post_p = port_map(pre), port_map(post)
    sw_names = {d["serial"]: (d.get("name") or d["serial"]) for d in pre["devices"]}
    for key, pp in pre_p.items():
        qp = post_p.get(key)
        label = f"{sw_names.get(key[0], key[0])} port {key[1]}"
        if qp is None:
            f.append(_finding("critical", "ports", f"{label} missing from post capture"))
            continue
        if pp.get("status") != qp.get("status"):
            sev = "critical" if pp.get("status") == "Connected" else "info"
            f.append(_finding(sev, "ports", f"{label} link", pp.get("status"), qp.get("status")))
        elif pp.get("status") == "Connected":
            if pp.get("speed") != qp.get("speed") or pp.get("duplex") != qp.get("duplex"):
                f.append(_finding("warn", "ports", f"{label} speed/duplex",
                                  f"{pp.get('speed')}/{pp.get('duplex')}",
                                  f"{qp.get('speed')}/{qp.get('duplex')}"))
        pre_poe = (pp.get("poe") or {}).get("isAllocated")
        post_poe = (qp.get("poe") or {}).get("isAllocated")
        if pre_poe and not post_poe:
            f.append(_finding("critical", "ports", f"{label} PoE no longer allocated"))
        new_errs = set(qp.get("errors") or []) - set(pp.get("errors") or [])
        new_warns = set(qp.get("warnings") or []) - set(pp.get("warnings") or [])
        for e in new_errs:
            f.append(_finding("warn", "ports", f"{label} new error: {e}"))
        for w in new_warns:
            f.append(_finding("info", "ports", f"{label} new warning: {w}"))

    # --- stacks
    def stack_map(cap):
        return {s["id"]: {m["serial"]: m.get("role") for m in s.get("members", [])}
                for s in (cap.get("stacks") or []) if isinstance(s, dict)}
    pre_s, post_s = stack_map(pre), stack_map(post)
    for sid, members in pre_s.items():
        if sid not in post_s:
            f.append(_finding("critical", "stacks", f"stack {sid} missing from post capture"))
            continue
        gone = set(members) - set(post_s[sid])
        for serial in gone:
            f.append(_finding("critical", "stacks", f"stack member {sw_names.get(serial, serial)} left stack {sid}"))

    # --- clients (wired focus; keyword clients escalate)
    if isinstance(pre.get("clients"), list) and isinstance(post.get("clients"), list):
        post_c = {c["mac"]: c for c in post["clients"]}
        for c in pre["clients"]:
            if c.get("status") != "Online":
                continue  # only judge clients that were up before
            q = post_c.get(c["mac"])
            name = c.get("description") or c.get("mac")
            where = f" ({c.get('recentDeviceName')}/{c.get('switchport')})" if c.get("switchport") else ""
            kw = c.get("keywords") or []
            if q is None or q.get("status") != "Online":
                sev = "critical" if kw or c.get("wired") else "warn"
                tag = f" [{','.join(kw)}]" if kw else ""
                f.append(_finding(sev, "clients",
                                  f"{name}{tag}{where} was Online pre, {'absent' if q is None else q.get('status')} post"))
            elif q.get("switchport") != c.get("switchport") and c.get("wired"):
                f.append(_finding("info", "clients",
                                  f"{name}{where} moved port", c.get("switchport"), q.get("switchport")))

    counts = {"critical": 0, "warn": 0, "info": 0}
    for x in f:
        counts[x["severity"]] += 1
    order = {"critical": 0, "warn": 1, "info": 2}
    f.sort(key=lambda x: order[x["severity"]])
    return {
        "networkId": pre["networkId"],
        "networkName": pre.get("networkName"),
        "pre": {"captureId": pre.get("captureId"), "at": pre.get("capturedAt")},
        "post": {"captureId": post.get("captureId"), "at": post.get("capturedAt")},
        "counts": counts,
        "verdict": "FAIL" if counts["critical"] else ("REVIEW" if counts["warn"] else "PASS"),
        "findings": f,
    }


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description="pre/post upgrade state capture + diff")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--net", default="all", help="network id, comma list, or 'all'")
    c.add_argument("--label", default="capture", help="e.g. pre / post")
    sub.add_parser("list")
    d = sub.add_parser("diff")
    d.add_argument("pre")
    d.add_argument("post")
    args = ap.parse_args()

    if args.cmd == "capture":
        from meraki_client import MerakiClient
        ids = capture(MerakiClient(), None if args.net == "all" else args.net.split(","), args.label)
        print("\n".join(ids))
    elif args.cmd == "list":
        for c in list_captures():
            print(f"{c['captureId']}  {c['networkName']}  devs={c['deviceCount']} clients={c['clientCount']}")
    elif args.cmd == "diff":
        report = diff(load_capture(args.pre), load_capture(args.post))
        print(json.dumps(report, indent=1))
        sys.exit(0 if report["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
