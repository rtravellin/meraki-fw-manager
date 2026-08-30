"""Builds upgrade wave plans and renders them as runbook / script / actions.

Platform reality this encodes (see docs/ARCHITECTURE.md):
- For template-bound networks the firmware VERSION can only be set at the
  template (dashboard, org-level admin).
- What IS per-network controllable: the upgrade's local TIME, the recurring
  upgrade window, and rollbacks. So a "plan" = template step (manual, phase 0)
  + per-network timing waves (API-automatable).
"""

import json

from collector import PRODUCT_LABELS, iso_now


def build_plan(snapshot, req):
    """req: {product, targetVersionId, targetVersionName, waves:[{name, time, networkIds}], notes}
    wave.time = "YYYY-MM-DDTHH:MM" interpreted in each network's local timezone."""
    product = req["product"]
    label = PRODUCT_LABELS.get(product, product)
    nets = {n["id"]: n for n in snapshot["networks"]}
    target_id = req.get("targetVersionId")
    target_name = req.get("targetVersionName") or target_id

    warnings = []
    waves = []
    seen = set()
    for w in req.get("waves", []):
        rows = []
        for nid in w.get("networkIds", []):
            n = nets.get(nid)
            if not n:
                warnings.append(f"Unknown network id {nid} skipped.")
                continue
            if nid in seen:
                warnings.append(f"{n['name']} appears in more than one wave; kept first occurrence.")
                continue
            seen.add(nid)
            p = n["products"].get(product, {})
            if p.get("current") == target_name:
                warnings.append(f"{n['name']} is already on {target_name}.")
            existing = p.get("nextUpgrade") or {}
            if existing.get("time"):
                to = (existing.get("toVersion") or {}).get("shortName") or "?"
                warnings.append(
                    f"{n['name']} already has an upgrade scheduled ({to} @ {existing['time']}); "
                    "this plan overwrites it — review the conflict before executing."
                )
            tz = n.get("timeZone") or n.get("fwTimezone") or "UTC"
            if tz.upper() in ("GMT", "UTC", "ETC/UTC"):
                warnings.append(
                    f"{n['name']}: network timezone is {tz} — the wave time will fire at GMT, "
                    "not the site's local time. Fix the network timezone first (org write needed)."
                )
            if n.get("fwTimezone") and n.get("timeZone") and n["fwTimezone"] != n["timeZone"]:
                warnings.append(
                    f"{n['name']}: firmware timezone is {n['fwTimezone']} but network timezone is "
                    f"{n['timeZone']} — plan uses {tz}; fix the window timezone as part of this change."
                )
            rows.append({
                "networkId": nid,
                "name": n["name"],
                "timeZone": tz,
                "current": p.get("current"),
                "bound": n.get("bound", False),
                "localTime": w["time"],
                "apiCall": {
                    "method": "PUT",
                    "path": f"/networks/{nid}/firmwareUpgrades",
                    "body": {
                        "timezone": tz,
                        "products": {
                            product: {
                                "nextUpgrade": {
                                    "time": _to_iso_local(w["time"]),
                                    "toVersion": {"id": str(target_id)},
                                }
                            }
                        },
                    },
                },
            })
        waves.append({"name": w.get("name") or f"Wave {len(waves) + 1}", "time": w["time"], "networks": rows})

    unassigned = [n["name"] for nid, n in nets.items()
                  if nid not in seen and product in n["products"]]
    bound_count = sum(1 for w in waves for r in w["networks"] if r["bound"])
    plan = {
        "createdAt": iso_now(),
        "product": product,
        "productLabel": label,
        "target": {"id": target_id, "name": target_name},
        "waves": waves,
        "warnings": warnings,
        "unassignedNetworks": unassigned,
        "boundNetworkCount": bound_count,
        "notes": req.get("notes", ""),
    }
    plan["runbookMd"] = render_runbook_md(plan, snapshot)
    plan["script"] = render_script(plan)
    return plan


def _to_iso_local(t):
    # "2026-09-04T04:00" -> Meraki accepts ISO8601; leave naive-local, the
    # per-network `timezone` field in the same PUT declares the zone.
    return t if len(t) > 16 else t + ":00"


def render_runbook_md(plan, snapshot):
    tpl_ids = sorted(snapshot["summary"].get("templates", {}).keys())
    lines = [
        f"# Firmware upgrade runbook — {plan['productLabel']} to {plan['target']['name']}",
        f"Generated {plan['createdAt']} by meraki-fw-manager. "
        f"Org: {(snapshot.get('org') or {}).get('name', '?')} ({(snapshot.get('org') or {}).get('id', '?')}).",
        "",
        "## Phase 0 — template-level version (MANUAL, org-level admin required)",
        "All target networks are bound to config template "
        + (", ".join(f"`{t}`" for t in tpl_ids) or "(unknown)")
        + ". The firmware **version** can only be set on the template, and the",
        "tag-scoped accounts cannot see templates — this step needs an org-level",
        "administrator:",
        "",
        "1. Dashboard > Organization > Firmware upgrades > Schedule upgrades.",
        f"2. Select the template; product {plan['productLabel']}; target **{plan['target']['name']}**.",
        "3. Set the initial date/time AT OR AFTER the latest wave below (each site's",
        "   per-network time is then pulled earlier per wave in Phase 1 — a site can be",
        "   rescheduled earlier than the template default, and never misses the train).",
        "",
        "## Phase 1 — per-site timing waves (API, needs write-capable key)",
        "Per-child rescheduling changes the TIME only; the version rides the template.",
        "",
    ]
    for w in plan["waves"]:
        lines.append(f"### {w['name']} — {w['time']} local time")
        lines.append("")
        lines.append("| Site | Current | Local TZ | API call |")
        lines.append("|---|---|---|---|")
        for r in w["networks"]:
            lines.append(
                f"| {r['name']} | {r['current'] or '?'} | {r['timeZone']} | "
                f"`PUT {r['apiCall']['path']}` |"
            )
        lines.append("")
    if plan["unassignedNetworks"]:
        lines += [
            f"**Not in any wave ({len(plan['unassignedNetworks'])}):** "
            + ", ".join(plan["unassignedNetworks"]),
            "These sites keep the template's default schedule from Phase 0.",
            "",
        ]
    lines += [
        "## Phase 2 — verify (pre/post state compare)",
        "- BEFORE each wave: capture baseline state for its sites (Verify tab, or",
        "  `python3 verify.py capture --net <ids> --label pre`). Captures MX uplinks,",
        "  every switch port, stacks, device firmware, and the client roster with",
        "  Verkada/BrightSign tagging.",
        "- AFTER devices settle (~15-30 min post-window): capture again with label",
        "  `post`, then Compare. PASS = no criticals; investigate any critical before",
        "  the next wave (down ports, missing keyword clients, cellular failover).",
        f"- Watch `GET /organizations/{(snapshot.get('org') or {}).get('id', '?')}/firmware/upgrades/byDevice` during the",
        "  window (History tab). To hold a later wave, reschedule its networks'",
        "  `nextUpgrade.time` further out.",
        "",
        "## Phase 3 — rollback path (14-day window, previous version only)",
        "`POST /networks/{networkId}/firmwareUpgrades/rollbacks` with",
        f'`{{"product": "{plan["product"]}", "reasons": [...], "toVersion": {{"id": "<previous>"}}}}`',
        "",
    ]
    if plan["warnings"]:
        lines.append("## Warnings")
        lines += [f"- {w}" for w in plan["warnings"]]
    if plan["notes"]:
        lines += ["", "## Notes", plan["notes"]]
    return "\n".join(lines)


def render_script(plan):
    lines = [
        "#!/bin/sh",
        f"# meraki-fw-manager wave scheduler — {plan['productLabel']} -> {plan['target']['name']}",
        f"# Generated {plan['createdAt']}. Requires a WRITE-capable Meraki API key.",
        "# Run: MK=<write-capable key> sh this_script.sh",
        '[ -n "$MK" ] || { echo "MK env var (API key) not set" >&2; exit 1; }',
        'B="https://api.meraki.com/api/v1"',
        "put() {  # $1 path, $2 json body",
        "  # --location-trusted re-sends the key across Meraki's api->shard redirect;",
        "  # --proto-redir =https keeps it from ever following to cleartext http.",
        '  curl -s --location-trusted --proto-redir "=https" \\',
        '    -X PUT -H "Authorization: Bearer $MK" \\',
        '    -H "Content-Type: application/json" -d "$2" -w " <- HTTP %{http_code}\\n" "$B$1"',
        "}",
        "",
    ]
    for w in plan["waves"]:
        lines.append(f"echo '== {w['name']} ({w['time']} local) =='")
        for r in w["networks"]:
            body = json.dumps(r["apiCall"]["body"]).replace("'", "'\\''")
            lines.append(f"echo -n '{r['name']}: '")
            lines.append(f"put '{r['apiCall']['path']}' '{body}'")
        lines.append("")
    return "\n".join(lines)
