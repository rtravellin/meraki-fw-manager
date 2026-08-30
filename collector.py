"""Pulls the org firmware picture into a single snapshot dict.

Everything here is GET-only. Endpoints are chosen to work even under
tag-scoped admin keys (no org-level access): org-level template and firmware
rollup endpoints 404 for such keys, so the fleet picture is assembled from
per-network reads instead.
"""

import concurrent.futures
import datetime
import json
import os

DATA_DIR = os.environ.get("MFM_DATA_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data")
SNAPSHOT_PATH = os.path.join(DATA_DIR, "snapshot.json")


def list_orgs(client):
    """[{id, name}] for every organization the key can see (GET-only)."""
    return [{"id": str(o["id"]), "name": o.get("name") or str(o["id"])}
            for o in client.get("/organizations")]


def resolve_org_id(client):
    """Pick the org for non-GUI callers (the verify CLI and the first-capture
    fresh-install path): MERAKI_ORG_ID, else the sole org, else raise listing the
    choices. The web server uses the non-raising server.org_id() + an org picker."""
    env = os.environ.get("MERAKI_ORG_ID")
    if env:
        return env
    orgs = client.get("/organizations")
    if len(orgs) == 1:
        return orgs[0]["id"]
    listing = ", ".join(f"{o['name']} ({o['id']})" for o in orgs)
    raise RuntimeError(
        f"This API key can see {len(orgs)} organizations. "
        f"Set MERAKI_ORG_ID to one of: {listing}"
    )

# Product keys as returned by /networks/{id}/firmwareUpgrades
PRODUCT_LABELS = {
    "appliance": "MX",
    "camera": "MV",
    "cellularGateway": "MG",
    "sensor": "MT",
    "switch": "MS",
    "switchCatalyst": "CS",
    "wireless": "MR",
}


def iso_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def collect(client, org_id):
    orgs = client.get("/organizations")
    org = next((o for o in orgs if str(o["id"]) == str(org_id)), None)
    if org is None:
        seen = ", ".join(str(o["id"]) for o in orgs) or "none"
        raise RuntimeError(
            f"Org {org_id} is not visible to this API key (saw: {seen}). "
            "Check MERAKI_ORG_ID."
        )

    networks = client.get_paginated(f"/organizations/{org_id}/networks")
    devices = client.get_paginated(f"/organizations/{org_id}/devices")
    statuses = client.get(f"/organizations/{org_id}/devices/statuses/overview")
    try:
        history = client.get_paginated(f"/organizations/{org_id}/firmware/upgrades/byDevice", per_page=300)
    except Exception:
        history = []

    # Per-network firmware state, fetched concurrently (24 nets, GET-only).
    def net_fw(n):
        try:
            return n["id"], client.get(f"/networks/{n['id']}/firmwareUpgrades")
        except Exception as e:
            return n["id"], {"_error": str(e)}

    fw_by_net = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for nid, fw in ex.map(net_fw, networks):
            fw_by_net[nid] = fw

    snapshot = {
        "fetchedAt": iso_now(),
        "org": org,
        "networks": [_network_row(n, fw_by_net.get(n["id"], {})) for n in networks],
        "devices": devices,
        "statuses": statuses,
        "history": history,
    }
    snapshot["summary"] = _summarize(snapshot)
    snapshot["advisories"] = _advisories(snapshot)
    return snapshot


def _network_row(n, fw):
    products = {}
    for prod, p in (fw.get("products") or {}).items():
        current = (p.get("currentVersion") or {})
        stable = [
            v for v in (p.get("availableVersions") or [])
            if v.get("releaseType") == "stable"
        ]
        products[prod] = {
            "label": PRODUCT_LABELS.get(prod, prod),
            "current": current.get("shortName"),
            "currentReleaseDate": current.get("releaseDate"),
            "currentReleaseType": current.get("releaseType"),
            "availableStable": [v.get("shortName") for v in stable],
            "availableVersions": p.get("availableVersions") or [],
            "nextUpgrade": p.get("nextUpgrade") or {},
            "lastUpgrade": p.get("lastUpgrade") or {},
            "isUpgradeAvailable": p.get("isUpgradeAvailable", False),
        }
    return {
        "id": n["id"],
        "name": n["name"],
        "tags": n.get("tags", []),
        "timeZone": n.get("timeZone"),
        "productTypes": n.get("productTypes", []),
        "bound": n.get("isBoundToConfigTemplate", False),
        "configTemplateId": n.get("configTemplateId"),
        "url": n.get("url"),
        "fwTimezone": fw.get("timezone"),
        "upgradeWindow": fw.get("upgradeWindow") or {},
        "products": products,
        "fwError": fw.get("_error"),
    }


def _summarize(snapshot):
    """Cross-fleet rollup: per product, version spread + candidate targets."""
    per_product = {}
    for net in snapshot["networks"]:
        for prod, p in net["products"].items():
            s = per_product.setdefault(prod, {
                "label": p["label"],
                "versions": {},
                "targets": {},
                "networksWithUpgradeAvailable": 0,
                "scheduled": 0,
            })
            cur = p["current"] or "unknown"
            s["versions"][cur] = s["versions"].get(cur, 0) + 1
            if p["isUpgradeAvailable"]:
                s["networksWithUpgradeAvailable"] += 1
            if (p["nextUpgrade"] or {}).get("time"):
                s["scheduled"] += 1
            for v in p["availableVersions"]:
                key = v.get("shortName")
                if not key:
                    continue
                t = s["targets"].setdefault(key, {
                    "releaseType": v.get("releaseType"),
                    "releaseDate": v.get("releaseDate"),
                    "availableOn": 0,
                })
                t["availableOn"] += 1
    templates = {}
    for net in snapshot["networks"]:
        if net["bound"]:
            templates.setdefault(net["configTemplateId"], 0)
            templates[net["configTemplateId"]] += 1
    return {
        "networkCount": len(snapshot["networks"]),
        "boundCount": sum(1 for n in snapshot["networks"] if n["bound"]),
        "templates": templates,
        "deviceCount": len(snapshot["devices"]),
        "products": per_product,
    }


def _advisories(snapshot):
    """Computed things-a-human-should-look-at."""
    adv = []
    nets = snapshot["networks"]

    # 1. Version drift: any product where the fleet is not on one version.
    for prod, s in snapshot["summary"]["products"].items():
        if len(s["versions"]) > 1:
            spread = ", ".join(f"{v} ×{c}" for v, c in sorted(s["versions"].items()))
            adv.append({
                "level": "warn",
                "kind": "drift",
                "text": f"{s['label']}: fleet is split across versions ({spread})",
            })

    # 2a. Networks left on GMT/UTC. If that isn't the site's real location, every
    # "local time" schedule (incl. the firmware window) fires in GMT rather than
    # the site's own zone, so an "off-hours" window can land mid-day.
    gmt_nets = [n["name"] for n in nets if (n["timeZone"] or "").upper() in ("GMT", "UTC", "ETC/UTC")]
    if gmt_nets:
        adv.append({
            "level": "warn",
            "kind": "gmt-timezone",
            "text": (
                f"{len(gmt_nets)}/{len(nets)} sites are set to GMT/UTC — confirm that's their real "
                "local timezone. If not, the upgrade window and any scheduled upgrade fire in GMT, "
                "not the site's own zone, so an off-hours window can land at the wrong time."
            ),
            "networks": gmt_nets,
        })

    # 2b. Upgrade-window timezone vs network timezone mismatch.
    tz_mismatch = [
        n["name"] for n in nets
        if n["fwTimezone"] and n["timeZone"] and n["fwTimezone"] != n["timeZone"]
    ]
    if tz_mismatch:
        sample = ", ".join(tz_mismatch[:5]) + ("…" if len(tz_mismatch) > 5 else "")
        adv.append({
            "level": "warn",
            "kind": "window-tz",
            "text": (
                f"{len(tz_mismatch)} network(s) have a firmware upgrade window timezone that "
                f"differs from the network's own timezone: {sample}"
            ),
            "networks": tz_mismatch,
        })

    # 2c. Networks not bound to a template while the rest of the fleet is.
    if any(n["bound"] for n in nets):
        unbound = [n["name"] for n in nets if not n["bound"]]
        if unbound:
            adv.append({
                "level": "warn",
                "kind": "unbound",
                "text": (
                    f"{len(unbound)} network(s) are NOT bound to the config template "
                    "(a new site mid-provisioning, or an escape-hatch site?): "
                    + ", ".join(unbound)
                ),
                "networks": unbound,
            })

    # 3. Products behind newest stable. NB: "newest stable" is the newest build
    # the API tags releaseType=stable; it is NOT the Cisco *recommended* stable
    # (a release-notes concept the API does not expose), which MSP guidance says
    # to target. So this is a ceiling to review, not a directive to jump to.
    for prod, s in snapshot["summary"]["products"].items():
        newest_stable = None
        for name, t in s["targets"].items():
            if t["releaseType"] == "stable":
                if not newest_stable or (t["releaseDate"] or "") > newest_stable[1]:
                    newest_stable = (name, t["releaseDate"] or "")
        if not newest_stable:
            continue
        behind = [
            n["name"] for n in nets
            if prod in n["products"]
            and n["products"][prod]["current"]
            and n["products"][prod]["current"] != newest_stable[0]
            and n["products"][prod]["isUpgradeAvailable"]
        ]
        if behind:
            adv.append({
                "level": "info",
                "kind": "behind",
                "product": prod,
                "target": newest_stable[0],
                "text": (
                    f"{s['label']}: {len(behind)}/{len(nets)} networks are behind the newest "
                    f"stable {newest_stable[0]} (newest available — confirm against the Cisco "
                    "recommended release before targeting it)."
                ),
                "networks": behind,
            })

    # 4. Nothing scheduled at all while upgrades are available.
    any_available = any(
        s["networksWithUpgradeAvailable"] for s in snapshot["summary"]["products"].values()
    )
    any_scheduled = any(
        s["scheduled"] for s in snapshot["summary"]["products"].values()
    )
    if any_available and not any_scheduled:
        adv.append({
            "level": "info",
            "kind": "idle",
            "text": "Upgrades are available but no network has a scheduled next upgrade.",
        })
    return adv


def load_snapshot():
    if os.path.exists(SNAPSHOT_PATH):
        with open(SNAPSHOT_PATH) as f:
            return json.load(f)
    return None


def save_snapshot(snapshot):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SNAPSHOT_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(snapshot, f)
    os.replace(tmp, SNAPSHOT_PATH)
