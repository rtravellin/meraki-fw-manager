/* Static-demo shim: intercept the app's /api/* calls and answer from the
   pre-generated demo data (window.DEMO). No backend, no network. Loaded before
   app.js so window.fetch is patched before the app runs. */
(function () {
  "use strict";
  var D = window.DEMO;
  function reply(obj) {
    return Promise.resolve(new Response(JSON.stringify(obj), {
      status: 200, headers: { "Content-Type": "application/json" },
    }));
  }
  var orig = window.fetch;
  window.fetch = function (input, opts) {
    var raw = typeof input === "string" ? input : (input && input.url) || "";
    var path;
    try { path = new URL(raw, location.href).pathname; } catch (e) { path = raw; }
    if (path.indexOf("/api/") === -1) return orig.apply(this, arguments);

    var method = (opts && opts.method) || "GET";
    var body = {};
    try { if (opts && opts.body) body = JSON.parse(opts.body); } catch (e) {}

    // read-only views — fully live from the demo snapshot
    if (path === "/api/config") return reply(D.config);
    if (path === "/api/orgs") return reply({ orgs: D.orgs, selected: (D.snapshot.org || {}).id });
    if (path === "/api/org") return reply({ ok: true, orgId: body.orgId });
    if (path === "/api/snapshot") return reply(D.snapshot);
    if (path === "/api/verify/captures") return reply(D.captures);
    if (path === "/api/verify/auto" && method === "GET") return reply(D.auto);
    if (path === "/api/history/live") {
      return reply(Object.assign({}, D.live, { fetchedAt: new Date().toISOString() }));
    }
    if (path === "/api/refresh") return reply({ ok: true, fetchedAt: D.snapshot.fetchedAt });

    // the Planner computes a real plan for the selection (client-side port)
    if (path === "/api/plan") return reply(window.buildPlan(D.snapshot, body));
    // Compare: the demo has one matching pre/post pair (Site 103)
    if (path === "/api/verify/diff") {
      if (body.pre === D.diffPair.pre && body.post === D.diffPair.post) return reply(D.diff);
      var a = (body.pre || "").split("/")[0], b = (body.post || "").split("/")[0];
      if (a && b && a !== b) return reply({ error: "captures are from different networks" });
      return reply({ error: "Demo: only the Site 103 pre → post pair has a matching post capture. Run the tool locally to compare your own captures." });
    }

    // simulated / disabled actions
    if (path === "/api/verify/capture") return reply({ ok: true, captureIds: ["demo/" + Date.now()] });
    if (path === "/api/verify/auto" && method === "POST") return reply({ ok: true, id: "demo-auto-verify" });
    if (path === "/api/verify/auto/cancel") return reply({ ok: true });
    if (path === "/api/execute" || path === "/api/rollback") {
      return reply({ error: "Demo mode: writes are disabled. Run the tool locally with a write-capable key and ALLOW_WRITES=1 to execute." });
    }
    return reply({ error: "demo: unhandled endpoint " + path });
  };
})();
