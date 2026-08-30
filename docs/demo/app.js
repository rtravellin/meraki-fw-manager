/* meraki-fw-manager UI */
let SNAP = null, CFG = null, PLAN = null;

const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const k of kids) e.append(k);
  return e;
};
const toast = (msg) => {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3500);
};

/* --- tabs --- */
document.querySelectorAll("#tabs button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.remove("active"));
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    $(`#tab-${b.dataset.tab}`).classList.add("active");
    history.replaceState(null, "", "#" + b.dataset.tab);
  })
);

/* --- data load --- */
const ago = (iso) => {
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const h = Math.round(mins / 60);
  return h < 24 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
};

let ORGS = { orgs: [], selected: null };

function showLoadError(msg) {
  $("#orgPicker").classList.remove("show");
  $("#loading").classList.add("show");
  $("#loading .load-card").replaceChildren(
    el("h2", {}, "Couldn't reach the Meraki Dashboard"),
    el("p", {}, String(msg)));
}

function showOrgPicker() {
  const list = $("#orgList");
  list.replaceChildren();
  for (const o of [...ORGS.orgs].sort((a, b) => a.name.localeCompare(b.name)))
    list.append(el("button", { class: "org-btn", onclick: () => selectOrg(o.id) }, o.name));
  $("#loading").classList.remove("show");
  $("#orgPicker").classList.add("show");
}

async function selectOrg(id) {
  $("#orgPicker").classList.remove("show");
  $("#loading").classList.add("show");
  const r = await fetch("/api/org", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ orgId: id }),
  }).then((r) => r.json()).catch((e) => ({ error: String(e) }));
  if (r.error) return showLoadError(r.error);
  ORGS.selected = id;
  await loadSnapshot();
}

async function loadSnapshot() {
  $("#loading").classList.add("show");
  const snap = await fetch("/api/snapshot").then((r) => r.json()).catch((e) => ({ error: String(e) }));
  if (snap.needsOrg) return showOrgPicker();
  if (snap.error) return showLoadError(snap.error);
  SNAP = snap;
  renderAll();
  $("#loading").classList.remove("show");
  await handleDeepLink();
}

async function load() {
  $("#loading").classList.add("show");
  try {
    const [cfg, orgs] = await Promise.all([
      fetch("/api/config").then((r) => r.json()),
      fetch("/api/orgs").then((r) => r.json()),
    ]);
    CFG = cfg;
    ORGS = orgs;
    if (orgs.error) return showLoadError(orgs.error);
    if ((orgs.orgs || []).length > 1 && !orgs.selected) return showOrgPicker();
    await loadSnapshot();
  } catch (e) {
    showLoadError(e);
  }
}

$("#switchOrg").addEventListener("click", showOrgPicker);

async function handleDeepLink() {
  const q = new URLSearchParams(location.search);
  if (q.get("pre") && q.get("post")) {
    document.querySelector('[data-tab="verify"]').click();
    await renderVerify();
    $("#diffPre").value = q.get("pre");
    $("#diffPost").value = q.get("post");
    $("#diffBtn").click();
  }
}

$("#refreshBtn").addEventListener("click", async () => {
  $("#refreshBtn").disabled = true;
  $("#refreshBtn").textContent = "Refreshing…";
  try {
    const r = await fetch("/api/refresh", { method: "POST" }).then((r) => r.json());
    if (r.error) toast("Refresh failed: " + r.error);
    else { SNAP = await fetch("/api/snapshot").then((r) => r.json()); renderAll(); toast("Snapshot updated."); }
  } finally {
    $("#refreshBtn").disabled = false;
    $("#refreshBtn").textContent = "Refresh from Dashboard";
  }
});

function renderAll() {
  const org = SNAP.org || {};
  const orgline = $("#orgline");
  orgline.textContent =
    `${org.name || "?"} · snapshot ${ago(SNAP.fetchedAt)} · ` +
    `${SNAP.summary.networkCount} networks / ${SNAP.summary.deviceCount} devices`;
  orgline.title = `org ${org.id || "?"} · ${SNAP.fetchedAt}`;
  $("#switchOrg").style.display = (ORGS.orgs || []).length > 1 ? "" : "none";
  const sb = $("#scopeBadge");
  if (CFG.allowWrites) { sb.textContent = "WRITES ENABLED"; sb.className = "badge badge-scope writes"; }
  else { sb.textContent = "WRITES OFF"; sb.className = "badge badge-scope readonly"; }
  sb.title = CFG.writeMode;
  renderFleet();
  renderAdvisories();
  renderPlannerControls();
  renderVerify();
  renderRollback();
  renderHistory();
  const hashTab = location.hash.slice(1);
  if (hashTab) document.querySelector(`#tabs button[data-tab="${hashTab}"]`)?.click();
}

/* --- fleet --- */
const PRODUCT_ORDER = ["appliance", "switch", "switchCatalyst", "wireless", "camera", "cellularGateway", "sensor"];

function newestStable(prod) {
  const t = SNAP.summary.products[prod]?.targets || {};
  let best = null;
  for (const [name, v] of Object.entries(t))
    if (v.releaseType === "stable" && (!best || (v.releaseDate || "") > best.date))
      best = { name, date: v.releaseDate || "" };
  return best?.name;
}

function renderFleet() {
  const prods = PRODUCT_ORDER.filter((p) => SNAP.summary.products[p]);
  const cards = $("#summaryCards");
  cards.replaceChildren();
  for (const p of prods) {
    const s = SNAP.summary.products[p];
    const versions = Object.entries(s.versions);
    const uniform = versions.length === 1;
    const target = newestStable(p);
    const cur = versions.map(([v, c]) => `${v}${uniform ? "" : ` ×${c}`}`).join(", ");
    const behind = s.networksWithUpgradeAvailable > 0;
    const card = el("div", { class: `card ${behind ? "state-warn" : "state-ok"}` },
      el("div", { class: "k" }, `${s.label} (${p})`),
      el("div", { class: "v" }, cur),
      el("div", { class: "k" }, behind ? `stable: ${target || "?"}` : "current"));
    cards.append(card);
  }

  const tbl = $("#fleetTable");
  tbl.replaceChildren();
  const head = el("tr", {}, el("th", {}, "Site"), el("th", {}, "Window"),
    ...prods.map((p) => el("th", {}, SNAP.summary.products[p].label)));
  tbl.append(el("thead", {}, head));
  const tb = el("tbody");
  const nets = [...SNAP.networks].sort((a, b) => a.name.localeCompare(b.name));
  for (const n of nets) {
    const w = n.upgradeWindow || {};
    const tzBad = n.fwTimezone && n.timeZone && n.fwTimezone !== n.timeZone;
    const hod = String(w.hourOfDay ?? "?");
    const winTxt = w.dayOfWeek ? `${w.dayOfWeek} ${hod.includes(":") ? hod : hod + ":00"} ${n.fwTimezone || ""}` : "—";
    const row = el("tr", {},
      el("td", { class: "name", title: n.id }, n.name + (n.bound ? " " : ""), n.bound ? el("span", { class: "badge", title: "Bound to template " + n.configTemplateId }, "tpl") : ""),
      el("td", {}, winTxt + " ", tzBad ? el("span", { class: "tz-flag", title: `Firmware window TZ (${n.fwTimezone}) ≠ network TZ (${n.timeZone})` }, "⚠") : ""));
    for (const p of prods) {
      const pd = n.products[p];
      if (!pd || !pd.current) { row.append(el("td", { class: "v-na" }, "—")); continue; }
      const target = newestStable(p);
      const cls = pd.isUpgradeAvailable && target && pd.current !== target ? "v-behind" : "v-ok";
      const next = pd.nextUpgrade?.time ? ` → ${pd.nextUpgrade.toVersion?.shortName || "?"} @ ${pd.nextUpgrade.time}` : "";
      row.append(el("td", { class: cls, title: `available: ${pd.availableStable.join(", ") || "none"}${next}` }, pd.current + (next ? " ⏱" : "")));
    }
    tb.append(row);
  }
  tbl.append(tb);

  const tpls = Object.entries(SNAP.summary.templates);
  $("#templateNote").textContent = tpls.length
    ? `${SNAP.summary.boundCount}/${SNAP.summary.networkCount} networks bound to template(s): ` +
      tpls.map(([t, c]) => `${t} (${c} networks)`).join(", ") +
      ". Firmware VERSION is set at the template (org-admin, dashboard); this tool plans per-site timing waves."
    : "No template bindings.";
}

/* --- advisories --- */
function renderAdvisories() {
  const list = $("#advList");
  list.replaceChildren();
  const advs = SNAP.advisories || [];
  $("#advCount").textContent = advs.filter((a) => a.level === "warn").length || "";
  if (!advs.length) list.append(el("p", {}, "No advisories. Fleet looks tidy."));
  for (const a of advs) {
    list.append(el("div", { class: `adv ${a.level}` },
      el("div", { class: "kind" }, `${a.level} · ${a.kind}`),
      el("div", {}, a.text),
      a.networks ? el("div", { class: "nets" }, a.networks.join(", ")) : ""));
  }
}

/* --- planner --- */
function renderPlannerControls() {
  const prodSel = $("#planProduct");
  prodSel.replaceChildren();
  for (const p of PRODUCT_ORDER.filter((p) => SNAP.summary.products[p]))
    prodSel.append(el("option", { value: p }, `${SNAP.summary.products[p].label} (${p})`));
  prodSel.onchange = fillTargets;
  fillTargets();
  if (!$("#waves").children.length) { addWave("Canary"); addWave("Wave 2"); }
}

function fillTargets() {
  const p = $("#planProduct").value;
  const sel = $("#planTarget");
  sel.replaceChildren();
  const targets = Object.entries(SNAP.summary.products[p]?.targets || {})
    .sort((a, b) => (b[1].releaseDate || "").localeCompare(a[1].releaseDate || ""));
  for (const [name, t] of targets) {
    // find a version id from any network's availableVersions
    let id = null;
    for (const n of SNAP.networks) {
      const v = (n.products[p]?.availableVersions || []).find((v) => v.shortName === name);
      if (v) { id = v.id; break; }
    }
    sel.append(el("option", { value: id || "", "data-name": name },
      `${name} (${t.releaseType}, ${(t.releaseDate || "").slice(0, 10)})`));
  }
}

let waveN = 0;
function addWave(name) {
  const id = `wave${++waveN}`;
  const sites = el("div", { class: "sites" });
  for (const n of [...SNAP.networks].sort((a, b) => a.name.localeCompare(b.name)))
    sites.append(el("label", {},
      el("input", { type: "checkbox", value: n.id }), n.name));
  $("#waves").append(el("div", { class: "wave", id },
    el("div", { class: "wave-head" },
      el("input", { type: "text", value: name || `Wave ${waveN}`, placeholder: "wave name" }),
      el("input", { type: "datetime-local" }),
      el("button", { class: "rm", title: "remove wave", onclick: (e) => e.target.closest(".wave").remove() }, "×")),
    sites));
}
$("#addWave").addEventListener("click", () => addWave());

$("#genPlan").addEventListener("click", async () => {
  const product = $("#planProduct").value;
  const opt = $("#planTarget").selectedOptions[0];
  if (!opt) return toast("Pick a target version.");
  const waves = [...document.querySelectorAll(".wave")].map((w) => ({
    name: w.querySelector("input[type=text]").value,
    time: w.querySelector("input[type=datetime-local]").value,
    networkIds: [...w.querySelectorAll("input[type=checkbox]:checked")].map((c) => c.value),
  })).filter((w) => w.networkIds.length);
  if (!waves.length) return toast("Assign at least one site to a wave.");
  if (waves.some((w) => !w.time)) return toast("Every wave needs a date/time.");
  const body = {
    product, targetVersionId: opt.value, targetVersionName: opt.dataset.name,
    waves, notes: $("#planNotes").value,
  };
  PLAN = await fetch("/api/plan", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }).then((r) => r.json());
  if (PLAN.error) return toast(PLAN.error);
  renderPlan();
});

function renderPlan() {
  $("#planRunbook").textContent = PLAN.runbookMd;
  $("#planActions").style.display = "flex";
  const pw = $("#planWarnings");
  pw.replaceChildren();
  for (const w of PLAN.warnings)
    pw.append(el("div", { class: "adv warn" }, w));
  const ex = $("#execBtn");
  ex.disabled = !CFG.allowWrites;
  ex.title = CFG.allowWrites ? "PUT the wave schedules to the Dashboard now"
    : "Disabled: writes are off. Export the script and run under change control, or relaunch with a write-capable key + ALLOW_WRITES=1.";
}

const dl = (name, text, type = "text/plain") => {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  a.click();
};
$("#dlRunbook").addEventListener("click", () => dl("runbook.md", PLAN.runbookMd, "text/markdown"));
$("#dlScript").addEventListener("click", () => dl("waves.sh", PLAN.script, "text/x-shellscript"));
$("#dlJson").addEventListener("click", () => dl("plan.json", JSON.stringify(PLAN, null, 2), "application/json"));

$("#execBtn").addEventListener("click", async () => {
  if (!PLAN) return;
  const calls = PLAN.waves.flatMap((w) => w.networks.map((n) => n.apiCall));
  if (!confirm(`Send ${calls.length} schedule PUTs to the Meraki Dashboard?`)) return;
  const r = await fetch("/api/execute", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ calls }),
  }).then((r) => r.json());
  if (r.error) return toast(r.error);
  const fails = r.results.filter((x) => !x.ok);
  toast(fails.length ? `${fails.length}/${r.results.length} calls failed — see console` : "All schedule calls succeeded.");
  if (fails.length) console.error(fails);
});

/* --- verify --- */
async function renderVerify() {
  for (const id of ["#capNet", "#autoNet"]) {
    const sel = $(id);
    if (!sel.children.length) {
      sel.append(el("option", { value: "" }, "All sites"));
      for (const n of [...SNAP.networks].sort((a, b) => a.name.localeCompare(b.name)))
        sel.append(el("option", { value: n.id }, n.name));
    }
  }
  renderAutoJobs();
  const caps = await fetch("/api/verify/captures").then((r) => r.json());
  const tbl = $("#capTable");
  tbl.replaceChildren();
  tbl.append(el("thead", {}, el("tr", {},
    ...["Captured (UTC)", "Site", "Label", "Devices", "Clients", "Capture id"].map((h) => el("th", {}, h)))));
  const tb = el("tbody");
  for (const c of [...caps].sort((a, b) => (b.capturedAt || "").localeCompare(a.capturedAt || ""))) {
    tb.append(el("tr", {},
      el("td", {}, (c.capturedAt || "").replace("T", " ").slice(0, 16)),
      el("td", { class: "name" }, c.networkName || c.networkId),
      el("td", {}, c.label || ""),
      el("td", {}, String(c.deviceCount)),
      el("td", {}, String(c.clientCount ?? "?")),
      el("td", {}, c.captureId)));
  }
  tb.children.length || tb.append(el("tr", {}, el("td", { colspan: 6 }, "No captures yet.")));
  tbl.append(tb);
  $("#diffBar").style.display = caps.length ? "flex" : "none";
  $("#verifyHint").style.display = caps.length ? "none" : "block";
  for (const dsel of [$("#diffPre"), $("#diffPost")]) {
    dsel.replaceChildren();
    for (const c of caps)
      dsel.append(el("option", { value: c.captureId },
        `${c.networkName} · ${(c.capturedAt || "").slice(5, 16)} · ${c.label}`));
  }
}

$("#capBtn").addEventListener("click", async () => {
  const btn = $("#capBtn");
  btn.disabled = true; btn.textContent = "Capturing…";
  try {
    const nid = $("#capNet").value;
    const r = await fetch("/api/verify/capture", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ networkIds: nid ? [nid] : null, label: $("#capLabel").value || "capture" }),
    }).then((r) => r.json());
    if (r.error) toast("Capture failed: " + r.error);
    else { toast(`Captured ${r.captureIds.length} network(s).`); renderVerify(); }
  } finally { btn.disabled = false; btn.textContent = "Capture state now"; }
});

$("#diffBtn").addEventListener("click", async () => {
  history.replaceState(null, "",
    `?pre=${encodeURIComponent($("#diffPre").value)}&post=${encodeURIComponent($("#diffPost").value)}#verify`);
  const r = await fetch("/api/verify/diff", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pre: $("#diffPre").value, post: $("#diffPost").value }),
  }).then((r) => r.json());
  const out = $("#diffOut");
  out.replaceChildren();
  if (r.error) return toast(r.error);
  out.append(el("h3", {},
    el("span", { class: `verdict-chip ${r.verdict}` }, r.verdict),
    `${r.networkName}: ${r.pre.at} → ${r.post.at} · ` +
    `${r.counts.critical} critical / ${r.counts.warn} warn / ${r.counts.info} info`));
  if (!r.findings.length)
    out.append(el("p", {}, "No differences — post-upgrade state matches the baseline."));
  for (const f of r.findings) {
    const delta = f.pre !== null && f.pre !== undefined ? ` ${f.pre} → ${f.post}` : "";
    out.append(el("div", { class: `finding ${f.severity}` },
      `[${f.area}] ${f.what}`, el("span", { class: "delta" }, delta)));
  }
});

/* --- history --- */
function renderHistory() {
  const tbl = $("#histTable");
  tbl.replaceChildren();
  tbl.append(el("thead", {}, el("tr", {},
    ...["Time (UTC)", "Device", "From", "To", "Status", "Batch"].map((h) => el("th", {}, h)))));
  const tb = el("tbody");
  const hist = [...(SNAP.history || [])]
    .filter((h) => h.upgrade?.time)
    .sort((a, b) => (b.upgrade.time || "").localeCompare(a.upgrade.time || ""));
  for (const h of hist) {
    tb.append(el("tr", {},
      el("td", {}, (h.upgrade.time || "").replace("T", " ").slice(0, 16)),
      el("td", { class: "name" }, h.name || h.serial),
      el("td", {}, h.upgrade.fromVersion?.shortName || "?"),
      el("td", {}, h.upgrade.toVersion?.shortName || "?"),
      el("td", { class: h.upgrade.status === "Completed" ? "v-ok" : "v-behind" }, h.upgrade.status || "?"),
      el("td", { title: "upgradeBatchId" }, h.upgrade.upgradeBatchId || "")));
  }
  tb.children.length || tb.append(el("tr", {}, el("td", { colspan: 6 }, "No upgrade history visible to this key.")));
  tbl.append(tb);
}

/* --- automated verify --- */
let AUTO_TIMER = null;
const JOB_STATE_TXT = {
  queued: "queued", capturing_pre: "capturing baseline", waiting: "watching upgrade",
  capturing_post: "capturing post", diffing: "comparing", done: "done",
  error: "error", cancelled: "cancelled",
};
const JOB_ACTIVE = new Set(["queued", "capturing_pre", "waiting", "capturing_post", "diffing"]);

$("#autoBtn").addEventListener("click", async () => {
  const nid = $("#autoNet").value;
  const maxWaitMinutes = Number($("#autoMax").value) || 45;
  if (!confirm(`Start hands-off auto-verify for ${nid ? "this site" : "all sites"}? ` +
    `It captures a baseline now and again after the upgrade settles (up to ${maxWaitMinutes} min).`)) return;
  const r = await fetch("/api/verify/auto", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ networkIds: nid ? [nid] : null, watchCompletion: $("#autoWatch").checked, maxWaitMinutes }),
  }).then((r) => r.json());
  if (r.error) return toast(r.error);
  toast("Auto-verify started.");
  renderAutoJobs();
});

async function renderAutoJobs() {
  const box = $("#autoJobs");
  let jobs = [];
  try { jobs = await fetch("/api/verify/auto").then((r) => r.json()); } catch { return; }
  box.replaceChildren();
  for (const j of jobs) {
    const active = JOB_ACTIVE.has(j.state);
    const cls = j.state === "done" ? "done" : (j.state === "error" || j.state === "cancelled") ? j.state : "";
    const head = el("div", { class: "job-head" },
      el("span", { class: `state ${active ? "running" : ""}` }, JOB_STATE_TXT[j.state] || j.state),
      el("span", {}, `${(j.networkIds && j.networkIds.length) ? j.networkIds.length + " site(s)" : "all sites"} · started ${ago(j.startedAt)}`));
    if (active)
      head.append(el("button", { class: "rm", title: "cancel", onclick: () => cancelJob(j.id) }, "×"));
    const node = el("div", { class: `job ${cls}` }, head, el("div", { class: "msg" }, j.message || ""));
    const prog = j.progress || {};
    if (j.state === "waiting" && (prog.completed || prog.inProgress || prog.failed))
      node.append(el("div", { class: "msg" },
        `devices — completed ${prog.completed || 0}, in progress ${prog.inProgress || 0}, failed ${prog.failed || 0}`));
    if (j.results && j.results.length) {
      const v = el("div", { class: "verdicts" });
      for (const r of j.results)
        v.append(el("span", { class: `verdict-chip ${r.verdict}`, title: `${r.counts.critical} critical / ${r.counts.warn} warn` },
          `${r.networkName}: ${r.verdict}`));
      node.append(v);
    }
    box.append(node);
  }
  const anyActive = jobs.some((j) => JOB_ACTIVE.has(j.state));
  if (anyActive && !AUTO_TIMER) AUTO_TIMER = setInterval(renderAutoJobs, 5000);
  if (!anyActive && AUTO_TIMER) { clearInterval(AUTO_TIMER); AUTO_TIMER = null; }
}

async function cancelJob(id) {
  await fetch("/api/verify/auto/cancel", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }),
  });
  renderAutoJobs();
}

/* --- rollback --- */
const netById = (id) => SNAP.networks.find((n) => n.id === id);
const rollbackOptions = (n) => PRODUCT_ORDER.filter((p) => n?.products?.[p]?.lastUpgrade?.fromVersion?.id);

function renderRollback() {
  const nsel = $("#rbNet");
  if (nsel.children.length) return;
  const eligible = [...SNAP.networks].filter((n) => rollbackOptions(n).length)
    .sort((a, b) => a.name.localeCompare(b.name));
  if (!eligible.length) {
    $("#rbHint").textContent = "No networks have a recent upgrade to roll back.";
    $("#rbNet").disabled = $("#rbProduct").disabled = $("#rbBtn").disabled = true;
    return;
  }
  for (const n of eligible) nsel.append(el("option", { value: n.id }, n.name));
  nsel.onchange = fillRollbackProducts;
  fillRollbackProducts();
}
function fillRollbackProducts() {
  const n = netById($("#rbNet").value);
  const psel = $("#rbProduct");
  psel.replaceChildren();
  for (const p of rollbackOptions(n))
    psel.append(el("option", { value: p }, `${SNAP.summary.products[p]?.label || p} (${p})`));
  psel.onchange = updateRollbackHint;
  updateRollbackHint();
}
function updateRollbackHint() {
  const n = netById($("#rbNet").value);
  const pd = n?.products?.[$("#rbProduct").value];
  const lu = pd?.lastUpgrade || {};
  const prev = lu.fromVersion?.shortName || "?";
  const days = lu.time ? Math.max(0, Math.round((Date.now() - new Date(lu.time)) / 86400000)) : null;
  const expired = days !== null && days > 14;
  $("#rbHint").textContent =
    `${pd?.current || "?"} → ${prev} (last upgraded ${days === null ? "?" : days + " d"} ago). ` +
    (expired ? "⚠ Meraki's 14-day rollback window has likely expired. " : "") +
    (CFG?.allowWrites ? "" : "Read-only: rollback disabled — relaunch with a write key + ALLOW_WRITES=1.");
  $("#rbBtn").disabled = !CFG?.allowWrites;
  $("#rbBtn").title = CFG?.allowWrites ? "POST the rollback to the Dashboard" : "Disabled: writes are off.";
}
$("#rbBtn").addEventListener("click", async () => {
  const n = netById($("#rbNet").value);
  const p = $("#rbProduct").value;
  const lu = n?.products?.[p]?.lastUpgrade || {};
  const toId = lu.fromVersion?.id;
  if (!toId) return toast("No previous version id for that product.");
  const prev = lu.fromVersion?.shortName || toId;
  if (!confirm(`Roll ${n.name} ${SNAP.summary.products[p]?.label || p} back to ${prev}? This schedules a firmware change on the Dashboard.`)) return;
  const r = await fetch("/api/rollback", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ networkId: n.id, product: p, toVersionId: toId, category: $("#rbCategory").value, reason: $("#rbReason").value }),
  }).then((r) => r.json());
  if (r.error) return toast("Rollback failed: " + r.error);
  toast(`Rollback to ${prev} scheduled for ${n.name}.`);
});

/* --- live upgrade monitor --- */
let LIVE_TIMER = null;
const liveChip = (label, n) =>
  el("div", { class: "card" }, el("div", { class: "v" }, String(n)), el("div", { class: "k" }, label));

$("#liveBtn").addEventListener("click", () => {
  if (LIVE_TIMER) {
    clearInterval(LIVE_TIMER); LIVE_TIMER = null;
    $("#liveBtn").textContent = "▶ Live upgrade monitor";
    $("#livePanel").style.display = "none";
    $("#liveStatus").textContent = "";
  } else {
    $("#liveBtn").textContent = "⏸ Stop live monitor";
    $("#livePanel").style.display = "block";
    pollLive();
    LIVE_TIMER = setInterval(pollLive, 30000);
  }
});
async function pollLive() {
  let d;
  try { d = await fetch("/api/history/live").then((r) => r.json()); } catch (e) { return; }
  if (d.error) { $("#liveStatus").textContent = "live fetch failed: " + d.error; return; }
  $("#liveStatus").textContent = `updated ${ago(d.fetchedAt)}`;
  const s = d.summary || {};
  $("#liveSummary").replaceChildren(
    liveChip("in progress", s.inProgress || 0),
    liveChip("completed", s.completed || 0),
    liveChip("failed", s.failed || 0));
  const tbl = $("#liveTable");
  tbl.replaceChildren();
  tbl.append(el("thead", {}, el("tr", {},
    ...["Time (UTC)", "Device", "Site", "From", "To", "Status", "Batch"].map((h) => el("th", {}, h)))));
  const tb = el("tbody");
  for (const r of d.rows || []) {
    const st = (r.status || "").toLowerCase();
    const cls = st === "completed" ? "done"
      : (st.includes("fail") || st.includes("cancel")) ? "failed"
      : (st && st !== "—" && !["idle", "unknown", "nothing scheduled"].includes(st)) ? "inprog" : "";
    tb.append(el("tr", {},
      el("td", {}, (r.time || "").replace("T", " ").slice(0, 16)),
      el("td", { class: "name" }, r.name || r.serial),
      el("td", {}, r.networkName || ""),
      el("td", {}, r.from || "?"),
      el("td", {}, r.to || "?"),
      el("td", { class: cls }, r.status || "—"),
      el("td", {}, r.batch || "")));
  }
  tb.children.length || tb.append(el("tr", {}, el("td", { colspan: 7 }, "No recent device upgrades reported.")));
  tbl.append(tb);
}

load();
