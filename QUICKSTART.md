# Meraki FW Manager — Quickstart

A local dashboard for Cisco Meraki firmware: fleet firmware matrix,
advisories, upgrade wave planning, and pre/post upgrade state verification
(Verkada / BrightSign aware). Everything runs on your machine; the only thing
it talks to is api.meraki.com, read-only unless you deliberately enable writes.

## 1. Install Python 3

Windows: Microsoft Store "Python 3.12" (or python.org). macOS/Linux: already
there. No packages to install — the tool is standard-library only.

## 2. Get your Meraki API key

Dashboard > your profile (top right) > My profile > API access > Generate.
The key inherits YOUR dashboard permissions. Keep it private.

## 3. Run

**Windows:** double-click `run.ps1` (or run it in PowerShell). It prompts for
the key and opens the browser.

**macOS/Linux:**
```bash
MERAKI_API_KEY=<your key> python3 server.py
```
Then open http://127.0.0.1:8474/

The server binds to 127.0.0.1 only — nothing on the network can reach it.

## 4. First use

- The first page load pulls a fresh org snapshot (~30s). "Refresh from
  Dashboard" re-pulls anytime.
- **Verify tab** — before an upgrade window: pick a site (or All), label it
  `pre`, Capture. After devices settle post-upgrade (~15–30 min): capture
  again as `post`, select the two captures, Compare. PASS means no criticals;
  every Verkada/BrightSign client, switch port, MX uplink, stack member, and
  device is accounted for. Firmware version changes show as info — that's the
  upgrade itself.
- **Planner tab** — build canary→wave schedules for a target version. It
  generates a runbook: the one manual template step (Phase 0, needs template
  access in dashboard), then per-site reschedules. With a read-only key the
  Execute button stays disabled and plans export as runbook/script instead.

## CLI (for scripting / scheduled tasks)

```bash
python3 verify.py capture --net all --label pre
python3 verify.py list
python3 verify.py diff <captureId-pre> <captureId-post>   # exit 0 only on PASS
```

Captures live in `data/verify/`. To watch different client keywords, edit
`KEYWORDS` at the top of `verify.py`.
