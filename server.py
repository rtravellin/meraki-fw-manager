"""meraki-fw-manager — local web GUI for Meraki firmware upgrade management.

Run:
    MERAKI_API_KEY=<key> python3 server.py
Then open http://127.0.0.1:8474/

Stdlib only. Read-only by default: live writes are refused unless the key
has write access AND ALLOW_WRITES=1 is set in the environment.
"""

import datetime
import json
import os
import re
import threading
import time
import urllib.parse
from http.server import HTTPServer, SimpleHTTPRequestHandler

import collector
import planner
import verify
from meraki_client import MerakiClient, MerakiError

PORT = int(os.environ.get("PORT", "8474"))
ROOT = os.path.dirname(os.path.abspath(__file__))
ALLOW_WRITES = os.environ.get("ALLOW_WRITES") == "1"
# Demo mode (MERAKI_API_KEY=demo): serve synthetic live/job data so every screen
# is populated for screenshots and first-run exploration, with no Dashboard calls.
_DEMO = os.environ.get("MERAKI_API_KEY") == "demo"

# The server binds to loopback only, but any web page in the user's browser can
# still reach 127.0.0.1. Only accept requests whose Host is loopback (defeats
# DNS-rebinding, which keeps the attacker's hostname) and, for state-changing
# POSTs, reject anything a browser marks as cross-site (defeats CSRF).
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
# The Execute endpoint is a firmware-scheduler, not a generic write proxy.
EXECUTE_PATH_RE = re.compile(r"/networks/[^/]+/firmwareUpgrades\Z")
NETWORK_ID_RE = re.compile(r"[A-Za-z0-9_-]+\Z")

_client = None
_org_id = None
_lock = threading.Lock()

# Background auto-verify jobs (capture pre -> watch upgrade -> capture post -> diff).
_jobs = {}
_jobs_lock = threading.Lock()


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def client():
    global _client
    with _lock:
        if _client is None:
            _client = MerakiClient()
        return _client


def org_id():
    """The active org id, or None if the key sees several and none is chosen
    yet (the GUI then shows an org picker). Never raises on multi-org."""
    global _org_id
    if _org_id is not None:
        return _org_id
    env = os.environ.get("MERAKI_ORG_ID")
    if env:
        _org_id = env
        return _org_id
    snap = collector.load_snapshot()
    cached = (snap.get("org") or {}).get("id") if snap else None
    if cached:
        _org_id = cached
        return _org_id
    try:
        orgs = collector.list_orgs(client())
    except Exception:
        return None
    if len(orgs) == 1:
        _org_id = orgs[0]["id"]
    return _org_id


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=os.path.join(ROOT, "static"), **kwargs)

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length)) if length else {}

    def _guard(self, state_changing):
        """Reject rebinding (bad Host) and cross-site POSTs (CSRF). Non-browser
        clients such as curl send neither Origin nor Sec-Fetch-Site and pass."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ALLOWED_HOSTS:
            self._json({"error": "request rejected: non-loopback Host header"}, 403)
            return False
        if state_changing:
            site = self.headers.get("Sec-Fetch-Site")
            if site and site not in ("same-origin", "none"):
                self._json({"error": "cross-site request refused"}, 403)
                return False
            origin = self.headers.get("Origin")
            if origin and (urllib.parse.urlparse(origin).hostname or "").lower() \
                    not in ALLOWED_HOSTS:
                self._json({"error": "cross-origin request refused"}, 403)
                return False
        return True

    def do_GET(self):
        if not self._guard(False):
            return
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/snapshot":
            oid = org_id()
            if oid is None:
                return self._json({"needsOrg": True,
                                   "error": "Select an organization to load."}, 409)
            snap = collector.load_snapshot()
            if snap is None or (snap.get("org") or {}).get("id") != oid:
                try:
                    snap = collector.collect(client(), oid)
                    collector.save_snapshot(snap)
                except Exception as e:
                    return self._json({"error": str(e)}, 502)
            return self._json(snap)
        if path == "/api/orgs":
            return self._orgs_list()
        if path == "/api/verify/captures":
            return self._json(verify.list_captures())
        if path == "/api/verify/auto":
            with _jobs_lock:
                jobs = sorted(_jobs.values(), key=lambda j: j["startedAt"], reverse=True)
                return self._json([_job_public(j) for j in jobs])
        if path == "/api/history/live":
            return self._history_live()
        if path == "/api/config":
            return self._json({
                "allowWrites": ALLOW_WRITES,
                # Describes the write MODE (the ALLOW_WRITES flag), not the API
                # key's own scope — the server does not probe the key's access.
                "writeMode": "writes enabled (ALLOW_WRITES=1)" if ALLOW_WRITES
                             else "read-only mode (writes disabled)",
            })
        if path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        if not self._guard(True):
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/refresh":
                oid = org_id()
                if oid is None:
                    return self._json({"needsOrg": True,
                                       "error": "Select an organization first."}, 409)
                snap = collector.collect(client(), oid)
                collector.save_snapshot(snap)
                return self._json({"ok": True, "fetchedAt": snap["fetchedAt"]})
            if path == "/api/org":
                return self._select_org(self._read_body())
            if path == "/api/plan":
                snap = collector.load_snapshot()
                if snap is None:
                    return self._json({"error": "no snapshot yet — refresh first"}, 409)
                return self._json(planner.build_plan(snap, self._read_body()))
            if path == "/api/verify/capture":
                body = self._read_body()
                nets = body.get("networkIds")
                ids = verify.capture(client(), nets if nets else None, body.get("label", "capture"))
                return self._json({"ok": True, "captureIds": ids})
            if path == "/api/verify/diff":
                body = self._read_body()
                report = verify.diff(
                    verify.load_capture(body["pre"]), verify.load_capture(body["post"])
                )
                return self._json(report)
            if path == "/api/execute":
                return self._execute(self._read_body())
            if path == "/api/rollback":
                return self._rollback(self._read_body())
            if path == "/api/verify/auto":
                return self._start_auto_verify(self._read_body())
            if path == "/api/verify/auto/cancel":
                jid = self._read_body().get("id")
                with _jobs_lock:
                    if jid in _jobs:
                        _jobs[jid]["cancel"] = True
                        return self._json({"ok": True})
                return self._json({"error": "no such job"}, 404)
            return self._json({"error": "unknown endpoint"}, 404)
        except MerakiError as e:
            return self._json({"error": str(e), "status": e.status}, 502)
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    def _execute(self, body):
        """Apply a plan's API calls. Hard-gated: refuses without ALLOW_WRITES=1."""
        if not ALLOW_WRITES:
            return self._json({
                "error": "Writes disabled. To execute, relaunch with a "
                         "write-capable key and ALLOW_WRITES=1, or export the "
                         "runbook/script and run it under change control.",
            }, 403)
        results = []
        for call in body.get("calls", []):
            path = call.get("path", "")
            if not EXECUTE_PATH_RE.match(path):
                results.append({"path": path, "ok": False,
                                "error": "refused: only /networks/{id}/firmwareUpgrades "
                                         "may be executed"})
                continue
            try:
                resp = client().put(path, call["body"])
                results.append({"path": path, "ok": True, "response": resp})
            except MerakiError as e:
                results.append({"path": path, "ok": False,
                                "status": e.status, "error": str(e.body)})
        return self._json({"results": results})

    def _rollback(self, body):
        """Roll a network's product back to a prior version. Write-gated; the
        request path is fixed server-side (only .../firmwareUpgrades/rollbacks),
        so this is not a generic write proxy."""
        if not ALLOW_WRITES:
            return self._json({
                "error": "Writes disabled. Relaunch with a write-capable key and "
                         "ALLOW_WRITES=1 to roll back, or run the rollback under "
                         "change control.",
            }, 403)
        nid = body.get("networkId")
        product = body.get("product")
        to_version = body.get("toVersionId")
        reason = (body.get("reason") or "").strip()
        category = body.get("category") or "other"
        if product not in collector.PRODUCT_LABELS:
            return self._json({"error": f"unknown product {product!r}"}, 400)
        if not nid or not to_version:
            return self._json({"error": "networkId and toVersionId are required"}, 400)
        if not NETWORK_ID_RE.match(str(nid)):
            return self._json({"error": "invalid networkId"}, 400)
        payload = {
            "product": product,
            "toVersion": {"id": str(to_version)},
            "reasons": [{"category": category,
                         "comment": reason or "rolled back via meraki-fw-manager"}],
        }
        try:
            resp = client().post(f"/networks/{nid}/firmwareUpgrades/rollbacks", payload)
            return self._json({"ok": True, "response": resp})
        except MerakiError as e:
            return self._json({"error": str(e.body) or str(e), "status": e.status}, 502)

    def _history_live(self):
        """Fresh org-wide byDevice upgrade status for the live upgrade-window view."""
        if _DEMO:
            return self._json(_demo_live())
        oid = org_id()
        if oid is None:
            return self._json({"needsOrg": True, "error": "Select an organization."}, 409)
        try:
            bydevice = client().get_paginated(
                f"/organizations/{oid}/firmware/upgrades/byDevice", per_page=300)
        except MerakiError as e:
            return self._json({"error": str(e), "status": e.status}, 502)
        except Exception as e:
            return self._json({"error": str(e)}, 502)
        snap = collector.load_snapshot() or {}
        s2n = {d["serial"]: d.get("networkId") for d in snap.get("devices", [])}
        names = {n["id"]: n["name"] for n in snap.get("networks", [])}
        _, summ = verify.upgrade_progress(bydevice, s2n)
        for r in summ["rows"]:
            r["networkName"] = names.get(r["networkId"], r["networkId"] or "—")
        summ["rows"].sort(key=lambda r: r.get("time") or "", reverse=True)
        return self._json({"fetchedAt": collector.iso_now(), "summary": summ["buckets"],
                           "rows": summ["rows"]})

    def _orgs_list(self):
        """Every organization the key can see, plus which one is active."""
        if _DEMO:
            o = (collector.load_snapshot() or {}).get("org") or {}
            return self._json({"orgs": [{"id": o.get("id"), "name": o.get("name")}] if o else [],
                               "selected": o.get("id")})
        try:
            orgs = collector.list_orgs(client())
        except MerakiError as e:
            return self._json({"error": str(e), "status": e.status}, 502)
        except Exception as e:
            return self._json({"error": str(e)}, 502)
        return self._json({"orgs": orgs, "selected": org_id()})

    def _select_org(self, body):
        """Choose the active organization by id (validated against the key)."""
        global _org_id
        oid = str(body.get("orgId") or "")
        if _DEMO:
            valid = {((collector.load_snapshot() or {}).get("org") or {}).get("id")}
        else:
            try:
                valid = {o["id"] for o in collector.list_orgs(client())}
            except MerakiError as e:
                return self._json({"error": str(e), "status": e.status}, 502)
        if oid not in valid:
            return self._json({"error": "unknown organization"}, 400)
        _org_id = oid
        return self._json({"ok": True, "orgId": oid})

    def _start_auto_verify(self, body):
        """Kick off a background job: capture pre -> watch the upgrade settle ->
        capture post -> diff. All API calls are GETs, so no write access needed."""
        snap = collector.load_snapshot()
        if snap is None:
            return self._json({"error": "no snapshot yet — refresh first"}, 409)
        nids = body.get("networkIds") or None
        job_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        job = {
            "id": job_id, "state": "queued", "message": "Starting…",
            "networkIds": nids, "startedAt": collector.iso_now(), "finishedAt": None,
            "preLabel": "pre-auto", "postLabel": "post-auto",
            "watchCompletion": body.get("watchCompletion", True) is not False,
            "pollSeconds": _clamp(body.get("pollSeconds"), 15, 600, 120),
            "settleSeconds": _clamp(body.get("settleMinutes"), 0, 240, 20) * 60,
            "maxWaitSeconds": _clamp(body.get("maxWaitMinutes"), 1, 240, 45) * 60,
            "stabilizeSeconds": _clamp(body.get("stabilizeSeconds"), 0, 600, 120),
            "preIds": [], "postIds": [], "results": [], "progress": {},
            "error": None, "cancel": False,
        }
        with _jobs_lock:
            _jobs[job_id] = job
        threading.Thread(target=_run_auto_verify, args=(job_id,), daemon=True).start()
        return self._json({"ok": True, "id": job_id})


def _job_public(j):
    return {k: v for k, v in j.items() if k != "cancel"}


def _run_auto_verify(job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None:
        return

    def upd(**kw):
        with _jobs_lock:
            job.update(kw)

    try:
        wc = MerakiClient()  # own client: avoids racing the UI client's shard base
        nids = job["networkIds"]
        snap = collector.load_snapshot() or {}
        org = (snap.get("org") or {}).get("id") or collector.resolve_org_id(wc)
        s2n = {d["serial"]: d.get("networkId") for d in snap.get("devices", [])}
        start_iso = job["startedAt"]

        upd(state="capturing_pre", message="Capturing baseline state…")
        pre_ids = verify.capture(wc, nids, job["preLabel"])
        upd(preIds=pre_ids, state="waiting", message="Waiting for the upgrade to settle…")

        waited = 0
        while waited < job["maxWaitSeconds"]:
            if job.get("cancel"):
                upd(state="cancelled", message="Cancelled.", finishedAt=collector.iso_now())
                return
            done = False
            if job["watchCompletion"]:
                try:
                    bd = wc.get_paginated(
                        f"/organizations/{org}/firmware/upgrades/byDevice", per_page=300)
                    settled, summ = verify.upgrade_progress(bd, s2n, nids, start_iso)
                    upd(progress=summ["buckets"])
                    done = settled
                except Exception:
                    pass
            elif waited >= job["settleSeconds"]:
                done = True
            if done:
                break
            time.sleep(job["pollSeconds"])
            waited += job["pollSeconds"]

        if job.get("cancel"):
            upd(state="cancelled", message="Cancelled.", finishedAt=collector.iso_now())
            return
        if job["stabilizeSeconds"]:
            time.sleep(job["stabilizeSeconds"])

        upd(state="capturing_post", message="Capturing post-upgrade state…")
        post_ids = verify.capture(wc, nids, job["postLabel"])
        upd(postIds=post_ids, state="diffing", message="Comparing pre vs post…")

        pre_by_net = {cid.split("/")[0]: cid for cid in pre_ids}
        results = []
        for cid in post_ids:
            net = cid.split("/")[0]
            pre = pre_by_net.get(net)
            if not pre:
                continue
            rep = verify.diff(verify.load_capture(pre), verify.load_capture(cid))
            results.append({
                "networkId": net, "networkName": rep.get("networkName"),
                "verdict": rep["verdict"], "counts": rep["counts"],
                "pre": pre, "post": cid,
            })
        results.sort(key=lambda r: {"FAIL": 0, "REVIEW": 1, "PASS": 2}.get(r["verdict"], 3))
        upd(results=results, state="done", finishedAt=collector.iso_now(),
            message=("Done — " + ", ".join(f"{r['networkName']}: {r['verdict']}"
                                            for r in results)) if results
                    else "Done (no matching networks).")
    except Exception as e:
        upd(state="error", message=str(e), error=str(e), finishedAt=collector.iso_now())


def _demo_live():
    """Synthetic live upgrade-window feed (demo mode only) — a wave mid-flight."""
    snap = collector.load_snapshot() or {}
    names = {n["id"]: n["name"] for n in snap.get("networks", [])}
    switches = [d for d in snap.get("devices", [])
                if (d.get("model") or "").startswith(("MS", "C9"))][:16]
    buckets = {"completed": 0, "inProgress": 0, "failed": 0, "other": 0}
    rows = []
    for i, d in enumerate(switches):
        if i >= len(switches) - 1:
            status, b = "Failed", "failed"
        elif i < len(switches) * 0.55:
            status, b = "Completed", "completed"
        else:
            status, b = "In progress", "inProgress"
        buckets[b] += 1
        rows.append({
            "serial": d["serial"], "name": d.get("name"), "networkId": d.get("networkId"),
            "networkName": names.get(d.get("networkId"), ""), "status": status,
            "from": "MS 18.1.7", "to": "MS 18.1.8",
            "time": f"2026-09-04T04:0{i % 6}:00Z", "batch": "888000000000900",
        })
    rows.sort(key=lambda r: {"In progress": 0, "Failed": 1, "Completed": 2}.get(r["status"], 3))
    return {"fetchedAt": collector.iso_now(), "summary": buckets, "rows": rows}


def _seed_demo_job():
    """Seed a finished auto-verify run (demo mode only) so the card shows verdicts."""
    _jobs["demo-auto-verify"] = {
        "id": "demo-auto-verify", "state": "done",
        "message": "Done — Site 103 Harbor Point: FAIL, Site 101 Riverside: PASS",
        "networkIds": ["L_9990000000000001002", "L_9990000000000001000"],
        "startedAt": "2026-09-04T04:00:00Z", "finishedAt": "2026-09-04T04:33:00Z",
        "preLabel": "pre-auto", "postLabel": "post-auto", "watchCompletion": True,
        "progress": {"completed": 6, "inProgress": 0, "failed": 1},
        "preIds": [], "postIds": [], "error": None,
        "results": [
            {"networkId": "L_9990000000000001002", "networkName": "Site 103 Harbor Point",
             "verdict": "FAIL", "counts": {"critical": 4, "warn": 1, "info": 2}},
            {"networkId": "L_9990000000000001000", "networkName": "Site 101 Riverside",
             "verdict": "PASS", "counts": {"critical": 0, "warn": 0, "info": 2}},
        ],
    }


def main():
    if _DEMO:
        _seed_demo_job()
    httpd = HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"meraki-fw-manager on http://127.0.0.1:{PORT}/ ("
          f"writes {'ENABLED' if ALLOW_WRITES else 'disabled'})")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
