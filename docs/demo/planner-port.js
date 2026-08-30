/* Client-side port of planner.build_plan (+ render_runbook_md / render_script)
   so the static demo's Planner computes real plans for any wave selection —
   not a baked example. Mirrors planner.py; keep in sync if that changes.
   Exposes window.buildPlan(snapshot, req). */
(function () {
  "use strict";
  var PRODUCT_LABELS = {
    appliance: "MX", camera: "MV", cellularGateway: "MG", sensor: "MT",
    switch: "MS", switchCatalyst: "CS", wireless: "MR",
  };
  var GMT = ["GMT", "UTC", "ETC/UTC"];

  function isoNow() { return new Date().toISOString().replace(/\.\d+Z$/, "Z"); }
  function toIsoLocal(t) { return t.length > 16 ? t : t + ":00"; }

  function renderRunbookMd(plan, snapshot) {
    var tplIds = Object.keys((snapshot.summary && snapshot.summary.templates) || {}).sort();
    var org = snapshot.org || {};
    var lines = [
      "# Firmware upgrade runbook — " + plan.productLabel + " to " + plan.target.name,
      "Generated " + plan.createdAt + " by meraki-fw-manager. Org: " +
        (org.name || "?") + " (" + (org.id || "?") + ").",
      "",
      "## Phase 0 — template-level version (MANUAL, org-level admin required)",
      "All target networks are bound to config template " +
        (tplIds.map(function (t) { return "`" + t + "`"; }).join(", ") || "(unknown)") +
        ". The firmware **version** can only be set on the template, and the",
      "tag-scoped accounts cannot see templates — this step needs an org-level",
      "administrator:",
      "",
      "1. Dashboard > Organization > Firmware upgrades > Schedule upgrades.",
      "2. Select the template; product " + plan.productLabel + "; target **" + plan.target.name + "**.",
      "3. Set the initial date/time AT OR AFTER the latest wave below (each site's",
      "   per-network time is then pulled earlier per wave in Phase 1 — a site can be",
      "   rescheduled earlier than the template default, and never misses the train).",
      "",
      "## Phase 1 — per-site timing waves (API, needs write-capable key)",
      "Per-child rescheduling changes the TIME only; the version rides the template.",
      "",
    ];
    plan.waves.forEach(function (w) {
      lines.push("### " + w.name + " — " + w.time + " local time", "");
      lines.push("| Site | Current | Local TZ | API call |", "|---|---|---|---|");
      w.networks.forEach(function (r) {
        lines.push("| " + r.name + " | " + (r.current || "?") + " | " + r.timeZone +
          " | `PUT " + r.apiCall.path + "` |");
      });
      lines.push("");
    });
    if (plan.unassignedNetworks.length) {
      lines.push("**Not in any wave (" + plan.unassignedNetworks.length + "):** " +
        plan.unassignedNetworks.join(", "),
        "These sites keep the template's default schedule from Phase 0.", "");
    }
    lines = lines.concat([
      "## Phase 2 — verify (pre/post state compare)",
      "- BEFORE each wave: capture baseline state for its sites (Verify tab, or",
      "  `python3 verify.py capture --net <ids> --label pre`). Captures MX uplinks,",
      "  every switch port, stacks, device firmware, and the client roster with",
      "  Verkada/BrightSign tagging.",
      "- AFTER devices settle (~15-30 min post-window): capture again with label",
      "  `post`, then Compare. PASS = no criticals; investigate any critical before",
      "  the next wave (down ports, missing keyword clients, cellular failover).",
      "- Watch `GET /organizations/" + (org.id || "?") + "/firmware/upgrades/byDevice` during the",
      "  window (History tab). To hold a later wave, reschedule its networks'",
      "  `nextUpgrade.time` further out.",
      "",
      "## Phase 3 — rollback path (14-day window, previous version only)",
      "`POST /networks/{networkId}/firmwareUpgrades/rollbacks` with",
      '`{"product": "' + plan.product + '", "reasons": [...], "toVersion": {"id": "<previous>"}}`',
      "",
    ]);
    if (plan.warnings.length) {
      lines.push("## Warnings");
      plan.warnings.forEach(function (w) { lines.push("- " + w); });
    }
    if (plan.notes) lines.push("", "## Notes", plan.notes);
    return lines.join("\n");
  }

  function renderScript(plan) {
    var lines = [
      "#!/bin/sh",
      "# meraki-fw-manager wave scheduler — " + plan.productLabel + " -> " + plan.target.name,
      "# Generated " + plan.createdAt + ". Requires a WRITE-capable Meraki API key.",
      "# Run: MK=<write-capable key> sh this_script.sh",
      '[ -n "$MK" ] || { echo "MK env var (API key) not set" >&2; exit 1; }',
      'B="https://api.meraki.com/api/v1"',
      "put() {  # $1 path, $2 json body",
      "  # --location-trusted re-sends the key across Meraki's api->shard redirect;",
      '  # --proto-redir =https keeps it from ever following to cleartext http.',
      '  curl -s --location-trusted --proto-redir "=https" \\',
      '    -X PUT -H "Authorization: Bearer $MK" \\',
      '    -H "Content-Type: application/json" -d "$2" -w " <- HTTP %{http_code}\\n" "$B$1"',
      "}",
      "",
    ];
    plan.waves.forEach(function (w) {
      lines.push("echo '== " + w.name + " (" + w.time + " local) =='");
      w.networks.forEach(function (r) {
        var body = JSON.stringify(r.apiCall.body).replace(/'/g, "'\\''");
        lines.push("echo -n '" + r.name + ": '");
        lines.push("put '" + r.apiCall.path + "' '" + body + "'");
      });
      lines.push("");
    });
    return lines.join("\n");
  }

  window.buildPlan = function (snapshot, req) {
    var product = req.product;
    var label = PRODUCT_LABELS[product] || product;
    var nets = {};
    snapshot.networks.forEach(function (n) { nets[n.id] = n; });
    var targetId = req.targetVersionId;
    var targetName = req.targetVersionName || targetId;

    var warnings = [], waves = [], seen = {};
    (req.waves || []).forEach(function (w) {
      var rows = [];
      (w.networkIds || []).forEach(function (nid) {
        var n = nets[nid];
        if (!n) { warnings.push("Unknown network id " + nid + " skipped."); return; }
        if (seen[nid]) { warnings.push(n.name + " appears in more than one wave; kept first occurrence."); return; }
        seen[nid] = true;
        var p = (n.products && n.products[product]) || {};
        if (p.current === targetName) warnings.push(n.name + " is already on " + targetName + ".");
        var existing = p.nextUpgrade || {};
        if (existing.time) {
          var to = (existing.toVersion && existing.toVersion.shortName) || "?";
          warnings.push(n.name + " already has an upgrade scheduled (" + to + " @ " + existing.time +
            "); this plan overwrites it — review the conflict before executing.");
        }
        var tz = n.timeZone || n.fwTimezone || "UTC";
        if (GMT.indexOf(tz.toUpperCase()) !== -1) {
          warnings.push(n.name + ": network timezone is " + tz + " — the wave time will fire at GMT, " +
            "not the site's local time. Fix the network timezone first (org write needed).");
        }
        if (n.fwTimezone && n.timeZone && n.fwTimezone !== n.timeZone) {
          warnings.push(n.name + ": firmware timezone is " + n.fwTimezone + " but network timezone is " +
            n.timeZone + " — plan uses " + tz + "; fix the window timezone as part of this change.");
        }
        var body = { timezone: tz, products: {} };
        body.products[product] = { nextUpgrade: { time: toIsoLocal(w.time), toVersion: { id: String(targetId) } } };
        rows.push({
          networkId: nid, name: n.name, timeZone: tz, current: p.current,
          bound: n.bound || false, localTime: w.time,
          apiCall: { method: "PUT", path: "/networks/" + nid + "/firmwareUpgrades", body: body },
        });
      });
      waves.push({ name: w.name || ("Wave " + (waves.length + 1)), time: w.time, networks: rows });
    });

    var unassigned = [];
    snapshot.networks.forEach(function (n) {
      if (!seen[n.id] && n.products && n.products[product]) unassigned.push(n.name);
    });
    var boundCount = 0;
    waves.forEach(function (w) { w.networks.forEach(function (r) { if (r.bound) boundCount++; }); });

    var plan = {
      createdAt: isoNow(), product: product, productLabel: label,
      target: { id: targetId, name: targetName }, waves: waves, warnings: warnings,
      unassignedNetworks: unassigned, boundNetworkCount: boundCount, notes: req.notes || "",
    };
    plan.runbookMd = renderRunbookMd(plan, snapshot);
    plan.script = renderScript(plan);
    return plan;
  };
})();
